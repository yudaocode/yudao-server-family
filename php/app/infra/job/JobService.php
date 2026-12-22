<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Transactions;
use app\framework\job\JobControlClient;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\quartz\CronExpression;
use app\framework\job\quartz\InvalidCronException;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\infra\enums\ErrorCode;
use app\infra\enums\JobStatus;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 定时任务管理（Java JobServiceImpl）。FPM 只写 infra_job（校验、落库）；Quartz 里的调度由调度进程（`yudao:job`）按库对齐
 * （php/AGENTS.md 第 3 节、第 9 节），所以这里没有 schedulerManager 的调用：创建直接以开启状态写入，暂停、恢复、删除只改库。
 * 需要调度进程回执的「执行一次」与「同步」经 JobControlClient 发 Channel 控制消息，收到确认才返回成功。
 */
final class JobService
{
    /** get_next_times 的 count 上限（Java 没有上限，很大的值会长时间计算并占满内存，同 Go）。 */
    public const int MAX_NEXT_TIMES = 10_000;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly JobRepository $repository,
        private readonly JobHandlerRegistry $handlers,
        private readonly YudaoConfig $config,
        private readonly JobControlClient $control,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * JobServiceImpl#createJob：校验 CRON、处理器名唯一（查重取第一行）、处理器已登记，插入。Java 先以 INIT 插入、加入
     * Quartz 后改为 NORMAL，这里直接写 NORMAL，结果相同。插入后表达式不再触发（如过去的年份）或计算出错时按系统异常
     * 回滚（Java 加入 Quartz 时抛 SchedulerException，事务随之回滚）；请求里的负数编号同样在插入后失败、不留行。
     */
    public function createJob(?int $operator, JobSaveReqVO $req): int
    {
        $this->validateCronExpression($req->cronExpression);

        return $this->saveWithHandlerLock($req->handlerName, function () use ($operator, $req): int {
            if ($this->repository->selectFirstByHandlerName($this->conn, $req->handlerName) !== null) {
                throw ServiceException::of(ErrorCode::jobHandlerExists());
            }
            $this->validateJobHandlerExists($req->handlerName);

            $id = $this->repository->insert($this->conn, [
                'id' => $req->id,
                'name' => $req->name,
                'status' => JobStatus::NORMAL,
                'handler_name' => $req->handlerName,
                'handler_param' => $req->handlerParam,
                'cron_expression' => $req->cronExpression,
                'retry_count' => $req->retryCount,
                'retry_interval' => $req->retryInterval,
                'monitor_timeout' => $req->monitorTimeout ?? 0,
            ], $operator);
            $this->validateWillFire($req->cronExpression);

            return $id;
        });
    }

    /**
     * JobServiceImpl#updateJob：只有开启状态可以修改；handlerParam 为 null 时不改（updateById 跳过 null），monitorTimeout
     * 为 null 时写 0。更新后表达式不再触发时按系统异常回滚（同创建）。处理器名改成其它未删除任务在用的名字时报 1_001_001_001（Java 不校验，同 Go、Rust）。
     */
    public function updateJob(?int $operator, JobSaveReqVO $req): void
    {
        $this->validateCronExpression($req->cronExpression);
        $this->saveWithHandlerLock($req->handlerName, function () use ($operator, $req): void {
            $this->updateLocked($operator, $req);
        });
    }

    /**
     * 任务在取锁后读取：锁外读到的处理器名可能已被别的请求改掉、又被新任务占用，据此跳过查重会留下两个同名任务。
     */
    private function updateLocked(?int $operator, JobSaveReqVO $req): void
    {
        $job = $this->validateJobExists($req->id);
        if ($job->status !== JobStatus::NORMAL) {
            throw ServiceException::of(ErrorCode::jobUpdateOnlyNormalStatus());
        }
        $this->validateJobHandlerExists($req->handlerName);
        if ($req->handlerName !== $job->handlerName
            && $this->repository->selectFirstByHandlerName($this->conn, $req->handlerName, $job->id) !== null) {
            throw ServiceException::of(ErrorCode::jobHandlerExists());
        }
        $values = [
            'name' => $req->name,
            'handler_name' => $req->handlerName,
            'cron_expression' => $req->cronExpression,
            'retry_count' => $req->retryCount,
            'retry_interval' => $req->retryInterval,
            'monitor_timeout' => $req->monitorTimeout ?? 0,
        ];
        if ($req->handlerParam !== null) {
            $values['handler_param'] = $req->handlerParam;
        }
        // Java 先 updateById，再 rescheduleJob 计算第一次触发：UPDATE 等行锁期间一次性表达式的时间已过时，同样抛异常回滚
        $this->repository->updateById($this->conn, $job->id, $values, $operator);
        $this->validateWillFire($req->cronExpression);
    }

    /**
     * JobServiceImpl#updateJobStatus：只能改为开启或暂停，且与当前状态不同；Quartz 的 resume、pause 由调度进程按库对齐。
     */
    public function updateJobStatus(?int $operator, int $id, int $status): void
    {
        if ($status !== JobStatus::NORMAL && $status !== JobStatus::STOP) {
            throw ServiceException::of(ErrorCode::jobChangeStatusInvalid());
        }
        $job = $this->validateJobExists($id);
        if ($job->status === $status) {
            throw ServiceException::of(ErrorCode::jobChangeStatusEquals());
        }
        $this->repository->updateById($this->conn, $id, ['status' => $status], $operator);
    }

    /**
     * JobServiceImpl#triggerJob：校验存在后，Java 立即在 Quartz 里触发一次（后台执行、不重试，暂停的任务同样执行）。手动触发
     * 不改 infra_job，对账看不见它，所以经 Channel 控制消息交给调度进程（第 3 节），等调度进程把它排进队列后的回执才返回；
     * 没有成功回执按系统异常，不伪造成功：命令没有发出、已发出而结果未知（可能已排队执行）、被拒绝三种文案见 JobControlClient。
     */
    public function triggerJob(int $id): void
    {
        $job = $this->validateJobExists($id);
        $this->control->trigger($job->id, $job->handlerName, $job->handlerParam);
    }

    /**
     * JobServiceImpl#syncJob：Java 按库重建 Quartz。调度进程立即读库、全量对齐调度（开启的任务含处理器未登记的，暂停的与已删除
     * 的停止调度）之后回执；没有回执同 triggerJob 按系统异常。
     */
    public function syncJob(): void
    {
        $this->control->sync();
    }

    /**
     * JobServiceImpl#deleteJob：逻辑删除（写 updater）；Quartz 里的删除由调度进程按库对齐。
     */
    public function deleteJob(?int $operator, int $id): void
    {
        $this->validateJobExists($id);
        $this->repository->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * JobServiceImpl#deleteJobList：先 selectByIds（空集合时 MyBatis 报错，按系统异常），不存在的编号忽略；null 成员按
     * `IN (..., null)` 匹配不到行，没有任何成员（`ids=`）才报系统异常（同参数配置的批量删除）。
     */
    public function deleteJobList(?int $operator, LongList $ids): void
    {
        if ($ids->values === [] && !$ids->hasNull()) {
            throw new \RuntimeException('selectByIds 的编号集合为空（MyBatis 拼出 IN ()）');
        }
        if ($ids->values === []) {
            return;
        }
        $this->repository->deleteByIds($this->conn, $ids->values, $operator);
    }

    public function getJob(int $id): ?JobDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @return array{0: int, 1: list<JobDO>}
     */
    public function getJobPage(PageParam $page, ?string $name, ?int $status, ?string $handlerName): array
    {
        return $this->repository->selectPage($this->conn, $page, $name, $status, $handlerName);
    }

    /**
     * JobController#getJobNextTimes：任务不存在返回空列表；表达式不能解析、count 为负数（ArrayList 的容量不合法）与超过
     * 上限时按系统异常。
     *
     * @return list<\DateTimeImmutable>
     */
    public function getJobNextTimes(int $id, int $count): array
    {
        $job = $this->getJob($id);
        if ($job === null) {
            return [];
        }
        try {
            $cron = CronExpression::parse($job->cronExpression);
        } catch (InvalidCronException $e) {
            throw new \RuntimeException('CRON 表达式 ' . $job->cronExpression . ' 不正确：' . $e->getReason(), 0, $e);
        }
        if ($count < 0) {
            throw new \RuntimeException('Illegal Capacity: ' . $count);
        }
        if ($count > self::MAX_NEXT_TIMES) {
            throw new \RuntimeException('count ' . $count . ' 超过上限 ' . self::MAX_NEXT_TIMES);
        }

        return $cron->nextTimes($this->config->now(), $count, $this->config->zone());
    }

    /**
     * 创建和修改都在取锁后查重、写入并校验首次触发时间。OceanBase 在事务内取行锁，其它库先取会话锁再开启事务。
     *
     * @template T
     * @param \Closure(): T $save
     * @return T
     */
    private function saveWithHandlerLock(string $handlerName, \Closure $save): mixed
    {
        $conn = $this->conn;
        if ($conn instanceof PDOConnection && $this->repository->usesHandlerRowLock($conn)) {
            return Transactions::run($conn, function () use ($conn, $handlerName, $save): mixed {
                $this->repository->lockHandlerRow($conn, $handlerName);

                return $save();
            }, Transactions::READ_COMMITTED);
        }

        return $this->withHandlerLock($handlerName, fn() => Transactions::run($this->conn, $save));
    }

    /**
     * 持有处理器名的命名锁执行（JobRepository#lockHandlerName），结束后释放。
     *
     * callback 正常返回即写入已提交（Transactions::run 提交后才返回），这时释放失败（查询
     * 出错，或 RELEASE_LOCK 报告没有释放）不改变结果：只记警告、照常返回，不把已保存的任务报成失败；锁随连接关闭释放（FPM
     * 每个请求新建连接、不断线重连，请求结束时关闭）。callback 抛出时释放失败同样不掩盖原异常。同社交用户的身份锁。
     *
     * @template T
     * @param \Closure(): T $callback
     * @return T
     */
    private function withHandlerLock(string $handlerName, \Closure $callback): mixed
    {
        $this->repository->lockHandlerName($this->conn, $handlerName);
        try {
            $result = $callback();
        } catch (\Throwable $e) {
            try {
                $this->repository->unlockHandlerName($this->conn, $handlerName);
            } catch (\Throwable) {
                // 锁随连接关闭释放，保留原异常
            }

            throw $e;
        }
        try {
            $this->repository->unlockHandlerName($this->conn, $handlerName);
        } catch (\Throwable $e) {
            $this->logger->warning('定时任务已保存，释放处理器名锁失败，锁随连接关闭释放', ['handlerName' => $handlerName, 'exception' => $e::class]);
        }

        return $result;
    }

    private function validateJobExists(?int $id): JobDO
    {
        $job = $id === null ? null : $this->getJob($id);
        if ($job === null) {
            throw ServiceException::of(ErrorCode::jobNotExists());
        }

        return $job;
    }

    private function validateJobHandlerExists(string $handlerName): void
    {
        if (!$this->handlers->has($handlerName)) {
            throw ServiceException::of(ErrorCode::jobHandlerBeanNotExists());
        }
    }

    private function validateCronExpression(string $expression): void
    {
        if (!CronExpression::isValid($expression)) {
            throw ServiceException::of(ErrorCode::jobCronExpressionValid());
        }
    }

    /**
     * Quartz scheduleJob、rescheduleJob 先计算第一次触发：没有时抛 SchedulerException（「will never fire」），计算出错时
     * 抛运行时异常，都按系统异常。
     */
    private function validateWillFire(string $expression): void
    {
        $first = CronExpression::parse($expression)->nextValidTimeAfter($this->config->now(), $this->config->zone());
        if ($first === null) {
            throw new \RuntimeException('Based on configured schedule, the given trigger will never fire: ' . $expression);
        }
    }
}
