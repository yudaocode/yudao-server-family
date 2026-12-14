<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\db\Db;
use app\framework\exception\ServiceException;
use app\framework\web\LongList;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use tests\Integration\IntegrationTestCase;

/**
 * 定时任务管理的写库规则（JobServiceImpl）。只改本用例建的行与借用的种子行（accessLogCleanJob、jobLogCleanJob 的处理器名
 * 要唯一，开始前逻辑删除种子行，结束时恢复），不改其它已有行。
 */
final class JobServiceTest extends IntegrationTestCase
{
    private const array HANDLERS = ['accessLogCleanJob', 'jobLogCleanJob'];

    /** @var list<int> */
    private array $seedIds = [];

    protected function setUp(): void
    {
        $query = Db::table(self::conn(), JobRepository::TABLE)->whereIn('handler_name', self::HANDLERS)->where('deleted', '=', 0);
        $this->seedIds = array_map(static fn(array $row): int => (int) $row['id'], array_values($query->select()->toArray()));
        if ($this->seedIds !== []) {
            Db::table(self::conn(), JobRepository::TABLE)->whereIn('id', $this->seedIds)->update(['deleted' => 1]);
        }
    }

    protected function tearDown(): void
    {
        Db::table(self::conn(), JobRepository::TABLE)->whereIn('handler_name', self::HANDLERS)->where('name', 'like', 'it-job-%')->update(['deleted' => 1]);
        if ($this->seedIds !== []) {
            Db::table(self::conn(), JobRepository::TABLE)->whereIn('id', $this->seedIds)->update(['deleted' => 0]);
        }
    }

    public function testCreateRulesAndRollback(): void
    {
        $service = self::make(JobService::class);
        // CRON → 处理器名唯一 → 处理器已登记
        self::assertSame(1_001_001_005, $this->code(fn() => $service->createJob(1, $this->req(cron: 'bad'))));
        self::assertSame(1_001_001_006, $this->code(fn() => $service->createJob(1, $this->req(handler: 'tokenCleanJob'))));
        // 表达式合法但不再触发、请求里的负数编号：插入后失败，事务回滚、不留行
        $before = $this->jobCount();
        try {
            $service->createJob(1, $this->req(cron: '0 0 0 1 1 ? 2000'));
            self::fail('不再触发的表达式应按系统异常失败');
        } catch (\RuntimeException $e) {
            self::assertStringContainsString('will never fire', $e->getMessage());
        }
        $negative = -(500_000 + random_int(0, 99_999));
        try {
            $service->createJob(1, $this->req(id: $negative));
            self::fail('负数编号应按系统异常失败');
        } catch (\RuntimeException) {
        }
        self::assertSame($before, $this->jobCount());
        self::assertSame(0, (int) Db::table(self::conn(), JobRepository::TABLE)->where('id', '=', $negative)->count());

        $id = $service->createJob(7, $this->req());
        $job = $service->getJob($id);
        self::assertNotNull($job);
        self::assertSame([1, 0, 'p'], [$job->status, $job->monitorTimeout, $job->handlerParam]);
        self::assertSame(1_001_001_001, $this->code(fn() => $service->createJob(7, $this->req())));
    }

    public function testUpdateAndStatusRules(): void
    {
        $service = self::make(JobService::class);
        $first = $service->createJob(7, $this->req());
        $second = $service->createJob(7, $this->req(handler: 'jobLogCleanJob'));
        // 改成其它任务在用的处理器名：报已存在（Java 不校验）
        self::assertSame(1_001_001_001, $this->code(fn() => $service->updateJob(7, $this->req(id: $first, handler: 'jobLogCleanJob'))));
        // handlerParam 为 null 不改、monitorTimeout 为 null 写 0
        $service->updateJob(8, $this->req(id: $first, param: null, monitor: null, name: 'it-job-改名'));
        $job = $service->getJob($first);
        self::assertNotNull($job);
        self::assertSame(['it-job-改名', 'p', 0], [$job->name, $job->handlerParam, $job->monitorTimeout]);
        self::assertSame(1_001_001_000, $this->code(fn() => $service->updateJob(8, $this->req(id: null))));
        // 状态切换：只写库
        self::assertSame(1_001_001_002, $this->code(fn() => $service->updateJobStatus(8, $first, 3)));
        self::assertSame(1_001_001_003, $this->code(fn() => $service->updateJobStatus(8, $first, 1)));
        $service->updateJobStatus(8, $first, 2);
        self::assertSame(1_001_001_004, $this->code(fn() => $service->updateJob(8, $this->req(id: $first))));
        // 删除写 updater；批量删除不校验存在，空集合为系统异常
        $service->deleteJobList(9, new LongList([$first, $second, 999_999_999]));
        $row = Db::table(self::conn(), JobRepository::TABLE)->where('id', '=', $first)->find();
        self::assertIsArray($row);
        self::assertTrue(Db::bit($row['deleted']));
        self::assertSame('9', $row['updater']);
        $this->expectException(\RuntimeException::class);
        $service->deleteJobList(9, new LongList([]));
    }

    public function testTriggerAndSyncFailWithoutScheduler(): void
    {
        // 本套件没有 Channel 服务（默认 127.0.0.1:2206 没人监听）：先校验存在，存在时因没有调度进程的回执按系统异常失败，
        // 不伪造成功；真实的 Channel 与调度进程回执由 E2E（e2e/php/test_php_job_schedule.py）覆盖
        $service = self::make(JobService::class);
        self::assertSame(1_001_001_000, $this->code(fn() => $service->triggerJob(999_999_999)));
        $id = $service->createJob(7, $this->req());
        $before = (int) Db::table(self::conn(), 'infra_job_log')->where('job_id', '=', $id)->count();
        self::assertSame(500, $this->code(fn() => $service->triggerJob($id)));
        self::assertSame(500, $this->code($service->syncJob(...)));
        self::assertSame($before, (int) Db::table(self::conn(), 'infra_job_log')->where('job_id', '=', $id)->count(), '没有回执时不写执行日志');
    }

    public function testHandlerNameLockIsExclusiveAcrossConnections(): void
    {
        $repository = self::make(JobRepository::class);
        $name = 'it-lock-' . self::suffix();
        $repository->lockHandlerName(self::conn(), $name);
        $other = new \PDO(self::pdoDsn(), self::pdoUser(), self::pdoPassword());
        $sql = "SELECT GET_LOCK(CONCAT('yudao:job_handler:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?))), 0)";
        $statement = $other->prepare($sql);
        $statement->execute([$name]);
        self::assertSame(0, (int) $statement->fetchColumn(), '持锁期间另一连接拿不到');
        $repository->unlockHandlerName(self::conn(), $name);
        $statement->execute([$name]);
        self::assertSame(1, (int) $statement->fetchColumn(), '释放后另一连接可以拿到');
    }

    public function testNextTimesRules(): void
    {
        $service = self::make(JobService::class);
        $id = $service->createJob(7, $this->req(cron: '0 30 4 * * ?'));
        $times = $service->getJobNextTimes($id, 3);
        self::assertCount(3, $times);
        self::assertSame('04:30:00', $times[0]->format('H:i:s'));
        self::assertSame([], $service->getJobNextTimes($id, 0));
        self::assertSame([], $service->getJobNextTimes(999_999_999, 5));
        foreach ([-1, JobService::MAX_NEXT_TIMES + 1] as $count) {
            try {
                $service->getJobNextTimes($id, $count);
                self::fail('count ' . $count . ' 应按系统异常失败');
            } catch (\RuntimeException) {
            }
        }
    }

    private function req(?int $id = null, string $handler = 'accessLogCleanJob', string $cron = '0 0 3 * * ?', ?string $param = 'p', ?int $monitor = null, string $name = 'it-job-任务'): JobSaveReqVO
    {
        return new JobSaveReqVO($id, $name, $handler, $param, $cron, 0, 0, $monitor);
    }

    private function jobCount(): int
    {
        return (int) Db::table(self::conn(), JobRepository::TABLE)->count();
    }

    private function code(\Closure $action): int
    {
        try {
            $action();
        } catch (ServiceException $e) {
            return $e->errorCode;
        }
        self::fail('应抛出业务异常');
    }

    private static function pdoDsn(): string
    {
        return self::testDatabase()['dsn'];
    }

    private static function pdoUser(): string
    {
        return self::testDatabase()['user'];
    }

    private static function pdoPassword(): string
    {
        return self::testDatabase()['password'];
    }

    /**
     * @return array{dsn: string, user: string, password: string}
     */
    private static function testDatabase(): array
    {
        $url = parse_url((string) getenv('YUDAO_TEST_DATABASE_URL'));
        if ($url === false || !isset($url['host'], $url['path'])) {
            throw new \RuntimeException('YUDAO_TEST_DATABASE_URL 无法解析');
        }

        return [
            'dsn' => 'mysql:host=' . $url['host'] . ';port=' . ($url['port'] ?? 3306) . ';dbname=' . ltrim($url['path'], '/') . ';charset=utf8mb4',
            'user' => rawurldecode($url['user'] ?? ''),
            'password' => rawurldecode($url['pass'] ?? ''),
        ];
    }
}
