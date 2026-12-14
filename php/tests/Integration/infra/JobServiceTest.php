<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\Db;
use app\framework\exception\ServiceException;
use app\framework\job\JobControlClient;
use app\framework\job\JobHandlerRegistry;
use app\framework\web\LongList;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use Psr\Log\AbstractLogger;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 定时任务管理的写库规则（JobServiceImpl）。只改本用例建的行与借用的种子行（accessLogCleanJob、jobLogCleanJob 的处理器名
 * 要唯一，开始前逻辑删除种子行，结束时恢复），不改其它已有行。
 */
final class JobServiceTest extends IntegrationTestCase
{
    private const array HANDLERS = ['accessLogCleanJob', 'jobLogCleanJob'];

    /** 处理器名锁的锁名（参数：处理器名），同 JobRepository。 */
    private const string LOCK_NAME = "CONCAT('yudao:job_handler:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?)))";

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
        $statement = $other->prepare('SELECT GET_LOCK(' . self::LOCK_NAME . ', 0)');
        $statement->execute([$name]);
        self::assertSame(0, (int) $statement->fetchColumn(), '持锁期间另一连接拿不到');
        $repository->unlockHandlerName(self::conn(), $name);
        $statement->execute([$name]);
        self::assertSame(1, (int) $statement->fetchColumn(), '释放后另一连接可以拿到');
        // 锁在另一连接手里时 RELEASE_LOCK 返回 0，本连接已不持有时返回 NULL：都按释放失败抛出
        foreach (['0', 'NULL'] as $expected) {
            try {
                $repository->unlockHandlerName(self::conn(), $name);
                self::fail('RELEASE_LOCK 返回 ' . $expected . ' 时应抛出');
            } catch (\RuntimeException $e) {
                self::assertStringContainsString('RELEASE_LOCK 返回 ' . $expected, $e->getMessage());
            }
            $other->prepare('SELECT RELEASE_LOCK(' . self::LOCK_NAME . ')')->execute([$name]);
        }
    }

    /**
     * 经正常的创建、修改入口：写入已提交之后释放处理器名锁失败，照常返回、记一条警告，行已提交，锁已不在，连接不在事务里、
     * 之后的创建照常；释放成功（RELEASE_LOCK 为 1）时不记警告。释放失败用触发器在写入里先放掉本连接的锁制造（之后的
     * RELEASE_LOCK 返回 NULL）。
     */
    public function testUnlockFailureAfterCommitKeepsResult(): void
    {
        $trigger = 'it_job_unlock_' . self::suffix();
        $release = 'DO RELEASE_LOCK(' . str_replace('?', 'NEW.handler_name', self::LOCK_NAME) . ')';
        self::mysql()->execute('CREATE TRIGGER `' . $trigger . '_i` AFTER INSERT ON ' . JobRepository::TABLE . " FOR EACH ROW BEGIN IF NEW.name = 'it-job-unlock' THEN " . $release . '; END IF; END');
        self::mysql()->execute('CREATE TRIGGER `' . $trigger . '_u` AFTER UPDATE ON ' . JobRepository::TABLE . " FOR EACH ROW BEGIN IF NEW.name = 'it-job-unlock-改' THEN " . $release . '; END IF; END');
        try {
            [$service, $conn, $logger] = $this->isolatedService();
            $warning = ['warning', '定时任务已保存，释放处理器名锁失败，锁随连接关闭释放', \RuntimeException::class];

            $id = $service->createJob(7, $this->req(name: 'it-job-unlock'));
            self::assertSame('it-job-unlock', $this->committedName($id), '创建已提交，另一连接可见');
            self::assertSame([$warning], $logger->records);
            self::assertNull($this->lockHolder('accessLogCleanJob'));
            self::assertFalse($this->inTransaction($conn));

            $service->updateJob(8, $this->req(id: $id, name: 'it-job-unlock-改'));
            self::assertSame('it-job-unlock-改', $this->committedName($id), '修改已提交，另一连接可见');
            self::assertSame([$warning, $warning], $logger->records);
            self::assertNull($this->lockHolder('accessLogCleanJob'));

            // 同一连接上的正常创建：释放成功，不再记警告
            $normal = $service->createJob(7, $this->req(handler: 'jobLogCleanJob'));
            self::assertSame('it-job-任务', $this->committedName($normal));
            self::assertCount(2, $logger->records);
            self::assertNull($this->lockHolder('jobLogCleanJob'));
            self::assertFalse($this->inTransaction($conn));
        } finally {
            self::mysql()->execute('DROP TRIGGER IF EXISTS `' . $trigger . '_i`');
            self::mysql()->execute('DROP TRIGGER IF EXISTS `' . $trigger . '_u`');
        }
    }

    /**
     * 写入已提交后连接被服务端断开：释放查询出错，结果照常返回、记警告，锁随连接关闭释放；callback 自身失败、连接也已断开时
     * 抛原异常，不记警告。
     */
    public function testUnlockFailureAfterConnectionKilled(): void
    {
        $kill = static function (ConnectionInterface $conn): void {
            self::assertInstanceOf(PDOConnection::class, $conn);
            $id = (int) $conn->query('SELECT CONNECTION_ID() AS id')[0]['id'];
            self::mysql()->execute('KILL ' . $id);
        };
        $repository = self::make(JobRepository::class);

        [$service, $conn, $logger] = $this->isolatedService();
        $id = $this->withHandlerLock($service, 'accessLogCleanJob', function () use ($repository, $conn, $kill): int {
            $id = $repository->insert($conn, [
                'name' => 'it-job-killed', 'status' => 1, 'handler_name' => 'accessLogCleanJob', 'handler_param' => 'p',
                'cron_expression' => '0 0 3 * * ?', 'retry_count' => 0, 'retry_interval' => 0, 'monitor_timeout' => 0,
            ], 7);
            $kill($conn);

            return $id;
        });
        self::assertSame('it-job-killed', $this->committedName($id));
        self::assertCount(1, $logger->records);
        self::assertSame('warning', $logger->records[0][0]);
        self::assertNotSame(\RuntimeException::class, $logger->records[0][2], '连接断开时是查询异常，不是 RELEASE_LOCK 的返回值');
        self::assertNull($this->lockHolder('accessLogCleanJob'));

        [$service, $conn, $logger] = $this->isolatedService();
        try {
            $this->withHandlerLock($service, 'jobLogCleanJob', static function () use ($conn, $kill): int {
                $kill($conn);
                if ($conn instanceof PDOConnection) {
                    throw new \DomainException('保存失败');
                }

                return 0;
            });
            self::fail('应抛出原异常');
        } catch (\DomainException $e) {
            self::assertSame('保存失败', $e->getMessage());
        }
        self::assertSame([], $logger->records);
        self::assertNull($this->lockHolder('jobLogCleanJob'));
    }

    /**
     * 用独立连接与记录日志的 logger 装配一个 JobService（其余依赖同容器）。
     *
     * @return array{0: JobService, 1: ConnectionInterface, 2: object{records: list<array{0: mixed, 1: string, 2: string}>}}
     */
    private function isolatedService(): array
    {
        $conn = ConnectionFactory::connect(self::make(YudaoConfig::class));
        $logger = new class extends AbstractLogger {
            /** @var list<array{0: mixed, 1: string, 2: string}> */
            public array $records = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $exception = $context['exception'] ?? '';
                $this->records[] = [$level, (string) $message, is_string($exception) ? $exception : ''];
            }
        };
        $service = new JobService(
            $conn,
            self::make(JobRepository::class),
            self::make(JobHandlerRegistry::class),
            self::make(YudaoConfig::class),
            self::make(JobControlClient::class),
            $logger,
        );

        return [$service, $conn, $logger];
    }

    /**
     * 调用 JobService 私有的 withHandlerLock。
     *
     * @template T
     * @param \Closure(): T $callback
     * @return T
     */
    private function withHandlerLock(JobService $service, string $handlerName, \Closure $callback): mixed
    {
        return (new \ReflectionMethod(JobService::class, 'withHandlerLock'))->invoke($service, $handlerName, $callback);
    }

    private function committedName(int $id): ?string
    {
        $name = Db::table(self::conn(), JobRepository::TABLE)->where('id', '=', $id)->value('name');

        return is_string($name) ? $name : null;
    }

    /** 持有该处理器名锁的连接编号（没有人持有时为 null），在测试自己的连接上查。 */
    private function lockHolder(string $handlerName): ?int
    {
        $holder = self::mysql()->query('SELECT IS_USED_LOCK(' . self::LOCK_NAME . ') AS holder', [$handlerName])[0]['holder'] ?? null;

        return $holder === null ? null : (int) $holder;
    }

    private static function mysql(): PDOConnection
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);

        return $conn;
    }

    private function inTransaction(ConnectionInterface $conn): bool
    {
        self::assertInstanceOf(PDOConnection::class, $conn);
        $pdo = $conn->getPdo();

        return $pdo instanceof \PDO && $pdo->inTransaction();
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
