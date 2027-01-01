<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\Db;
use app\framework\db\NamedLock;
use app\framework\job\JobControlClient;
use app\framework\job\JobHandlerRegistry;
use app\framework\web\binding\LongList;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use Psr\Log\AbstractLogger;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;
use think\db\exception\PDOException;
use think\db\PDOConnection;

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
        self::assertSame(1_001_001_006, $this->code(fn() => $service->createJob(1, $this->req(handler: 'itNotRegisteredJob'))));
        // 表达式合法但不再触发、请求里的负数编号：插入后失败，事务回滚、不留行
        $before = $this->jobCount();
        try {
            $service->createJob(1, $this->req(cron: '0 0 0 1 1 ? 2000'));
            self::fail('不再触发的表达式应按系统异常失败');
        } catch (\RuntimeException $e) {
            self::assertStringContainsString('will never fire', $e->getMessage());
        }
        $negative = -(500_000 + random_int(0, 99_999));
        if (self::isPostgres()) {
            // PostgreSQL：主键取序列（Java @KeySequence 覆盖请求的编号），负数编号不生效、创建成功
            $created = $service->createJob(1, $this->req(id: $negative));
            self::assertGreaterThan(0, $created);
            Db::table(self::conn(), JobRepository::TABLE)->where('id', '=', $created)->delete(); // 本用例按全表行数核对
        } else {
            try {
                $service->createJob(1, $this->req(id: $negative));
                self::fail('负数编号应按系统异常失败');
            } catch (\RuntimeException|PDOException) {
            }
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
        $other = self::newConnection();
        self::assertSame(0, NamedLock::get($other, JobRepository::HANDLER_LOCK_PREFIX, $name, 0), '持锁期间另一连接拿不到');
        $repository->unlockHandlerName(self::conn(), $name);
        self::assertSame(1, NamedLock::get($other, JobRepository::HANDLER_LOCK_PREFIX, $name, 0), '释放后另一连接可以拿到');
        // 锁在另一连接手里时释放返回 0，本连接已不持有时返回 NULL（PostgreSQL 由 pg_advisory_unlock 与 pg_locks 换算成
        // 同样的值）：都按释放失败抛出
        foreach (['0', 'NULL'] as $expected) {
            try {
                $repository->unlockHandlerName(self::conn(), $name);
                self::fail('RELEASE_LOCK 返回 ' . $expected . ' 时应抛出');
            } catch (\RuntimeException $e) {
                self::assertStringContainsString('RELEASE_LOCK 返回 ' . $expected, $e->getMessage());
            }
            NamedLock::release($other, JobRepository::HANDLER_LOCK_PREFIX, $name);
        }
        $other->close();
    }

    /**
     * 经正常的创建、修改入口：写入已提交之后释放处理器名锁失败，照常返回、记一条警告，行已提交，锁已不在，连接不在事务里、
     * 之后的创建照常；释放成功（RELEASE_LOCK 为 1）时不记警告。释放失败用触发器在写入里先放掉本连接的锁制造（之后的
     * 释放返回 NULL）：MySQL 触发器 `DO RELEASE_LOCK`，PostgreSQL 的 plpgsql 触发器 `pg_advisory_unlock`，
     * SQL Server 触发器 `sp_releaseapplock`。
     */
    public function testUnlockFailureAfterCommitKeepsResult(): void
    {
        $trigger = 'it_job_unlock_' . self::suffix();
        if (self::isPostgres()) {
            $lockKey = sprintf(str_replace('?', '%s', NamedLock::postgresKey(self::pdo())), "'yudao:job_handler:'", 'NEW.handler_name');
            // openGauss 不允许普通用户在 public 下建函数，放在单独的 schema
            self::pdo()->execute('CREATE SCHEMA ' . $trigger);
            self::pdo()->execute('CREATE FUNCTION ' . $trigger . ".unlock() RETURNS trigger LANGUAGE plpgsql AS \$\$ BEGIN IF NEW.name IN ('it-job-unlock', 'it-job-unlock-改') THEN "
                . "PERFORM pg_advisory_unlock($lockKey); "
                . 'END IF; RETURN NEW; END $$');
            self::pdo()->execute('CREATE TRIGGER ' . $trigger . '_i AFTER INSERT ON ' . JobRepository::TABLE . ' FOR EACH ROW EXECUTE PROCEDURE ' . $trigger . '.unlock()');
            self::pdo()->execute('CREATE TRIGGER ' . $trigger . '_u AFTER UPDATE ON ' . JobRepository::TABLE . ' FOR EACH ROW EXECUTE PROCEDURE ' . $trigger . '.unlock()');
        } elseif (self::isSqlServer()) {
            foreach (['i' => ['INSERT', 'it-job-unlock'], 'u' => ['UPDATE', 'it-job-unlock-改']] as $suffix => [$event, $name]) {
                self::pdo()->execute('CREATE TRIGGER ' . $trigger . '_' . $suffix . ' ON ' . JobRepository::TABLE . ' AFTER ' . $event . ' AS BEGIN SET NOCOUNT ON; '
                    . "DECLARE @lock nvarchar(255); SELECT @lock = 'yudao:job_handler:' + LOWER(CONVERT(varchar(40), HASHBYTES('SHA1', CAST(handler_name AS varchar(64))), 2)) "
                    . "FROM inserted WHERE name = N'$name'; IF @lock IS NOT NULL EXEC sp_releaseapplock @Resource = @lock, @LockOwner = 'Session'; END");
            }
        } else {
            $release = "DO RELEASE_LOCK(CONCAT('yudao:job_handler:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', NEW.handler_name))))";
            self::pdo()->execute('CREATE TRIGGER `' . $trigger . '_i` AFTER INSERT ON ' . JobRepository::TABLE . " FOR EACH ROW BEGIN IF NEW.name = 'it-job-unlock' THEN " . $release . '; END IF; END');
            self::pdo()->execute('CREATE TRIGGER `' . $trigger . '_u` AFTER UPDATE ON ' . JobRepository::TABLE . " FOR EACH ROW BEGIN IF NEW.name = 'it-job-unlock-改' THEN " . $release . '; END IF; END');
        }
        try {
            [$service, $conn, $logger] = $this->isolatedService();
            $warning = ['warning', '定时任务已保存，释放处理器名锁失败，锁随连接关闭释放', \RuntimeException::class];

            $id = $service->createJob(7, $this->req(name: 'it-job-unlock'));
            self::assertSame('it-job-unlock', $this->committedName($id), '创建已提交，另一连接可见');
            self::assertSame([$warning], $logger->records);
            self::assertFalse($this->lockHeld('accessLogCleanJob'));
            self::assertFalse($this->inTransaction($conn));

            $service->updateJob(8, $this->req(id: $id, name: 'it-job-unlock-改'));
            self::assertSame('it-job-unlock-改', $this->committedName($id), '修改已提交，另一连接可见');
            self::assertSame([$warning, $warning], $logger->records);
            self::assertFalse($this->lockHeld('accessLogCleanJob'));

            // 同一连接上的正常创建：释放成功，不再记警告
            $normal = $service->createJob(7, $this->req(handler: 'jobLogCleanJob'));
            self::assertSame('it-job-任务', $this->committedName($normal));
            self::assertCount(2, $logger->records);
            self::assertFalse($this->lockHeld('jobLogCleanJob'));
            self::assertFalse($this->inTransaction($conn));
        } finally {
            if (self::isPostgres()) {
                self::pdo()->execute('DROP TRIGGER IF EXISTS ' . $trigger . '_i ON ' . JobRepository::TABLE);
                self::pdo()->execute('DROP TRIGGER IF EXISTS ' . $trigger . '_u ON ' . JobRepository::TABLE);
                self::pdo()->execute('DROP SCHEMA IF EXISTS ' . $trigger . ' CASCADE');
            } elseif (self::isSqlServer()) {
                self::pdo()->execute('DROP TRIGGER IF EXISTS ' . $trigger . '_i, ' . $trigger . '_u');
            } else {
                self::pdo()->execute('DROP TRIGGER IF EXISTS `' . $trigger . '_i`');
                self::pdo()->execute('DROP TRIGGER IF EXISTS `' . $trigger . '_u`');
            }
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
            if (self::isPostgres()) {
                $pid = (int) $conn->query('SELECT pg_backend_pid() AS id')[0]['id'];
                self::pdo()->query('SELECT pg_terminate_backend(?) AS killed', [$pid]);
            } elseif (self::isSqlServer()) {
                $id = (int) $conn->query('SELECT @@SPID AS id')[0]['id'];
                self::pdo()->execute('KILL ' . $id);
            } else {
                $id = (int) $conn->query('SELECT CONNECTION_ID() AS id')[0]['id'];
                self::pdo()->execute('KILL ' . $id);
            }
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
        self::assertTrue($this->lockReleased('accessLogCleanJob'));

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
        self::assertTrue($this->lockReleased('jobLogCleanJob'));
    }

    /** 任务表没有任何物理记录时，多个进程同时创建同名任务只有一个成功，也不留下加锁用的行。 */
    public function testConcurrentCreateInEmptyTable(): void
    {
        $table = JobRepository::TABLE;
        $backup = 'it_job_backup_' . self::suffix();
        if (self::isSqlServer()) {
            self::pdo()->execute("SELECT * INTO $backup FROM $table");
        } else {
            self::pdo()->execute("CREATE TABLE $backup " . (self::isPostgres() ? "(LIKE $table)" : "LIKE $table"));
            self::pdo()->execute("INSERT INTO $backup SELECT * FROM $table");
        }
        try {
            self::pdo()->execute("DELETE FROM $table");
            $startAt = microtime(true) + 8;
            $children = [];
            for ($i = 0; $i < 6; $i++) {
                $children[] = $this->startChild(0, 'accessLogCleanJob', 'it-job-并发' . $i, $startAt);
            }
            $results = array_map($this->finishChild(...), $children);
            self::assertCount(1, array_filter($results, static fn(array $r): bool => isset($r['id'])), json_encode($results, JSON_THROW_ON_ERROR));
            self::assertCount(5, array_filter($results, static fn(array $r): bool => ($r['code'] ?? 0) === 1_001_001_001), json_encode($results, JSON_THROW_ON_ERROR));
            self::assertSame(1, $this->jobCount());
        } finally {
            self::pdo()->execute("DELETE FROM $table");
            if (self::isSqlServer()) {
                $columns = '[' . implode('], [', array_keys(self::pdo()->getFields($table))) . ']';
                self::pdo()->execute("SET IDENTITY_INSERT $table ON; INSERT INTO $table ($columns) SELECT $columns FROM $backup; SET IDENTITY_INSERT $table OFF");
            } else {
                self::pdo()->execute("INSERT INTO $table SELECT * FROM $backup");
            }
            self::pdo()->execute("DROP TABLE $backup");
        }
    }

    /**
     * 修改等锁期间，任务的处理器名被别的请求改掉、旧名字又被新任务占用：取锁后按最新的名字查重，不能用等锁前读到的旧值跳过。
     */
    public function testUpdateChecksHandlerReadAfterLock(): void
    {
        $id = self::make(JobService::class)->createJob(7, $this->req());
        $repository = self::make(JobRepository::class);
        $locker = self::newConnection();
        $rowLock = $repository->usesHandlerRowLock($locker);
        if ($rowLock) {
            $locker->startTrans();
            $repository->lockHandlerRow($locker, 'accessLogCleanJob');
        } else {
            $repository->lockHandlerName($locker, 'accessLogCleanJob');
        }
        $child = $this->startChild($id, 'accessLogCleanJob', 'it-job-旧请求', 0);
        self::assertSame("ready\n", fgets($child['stdout']));
        usleep(1_500_000); // 子进程已停在处理器名锁上
        self::assertTrue(proc_get_status($child['process'])['running']);
        Db::table(self::conn(), JobRepository::TABLE)->where('id', '=', $id)->update(['handler_name' => 'jobLogCleanJob']);
        $other = $repository->insert(self::conn(), [
            'name' => 'it-job-新任务', 'status' => 1, 'handler_name' => 'accessLogCleanJob', 'handler_param' => 'p',
            'cron_expression' => '0 0 3 * * ?', 'retry_count' => 0, 'retry_interval' => 0, 'monitor_timeout' => 0,
        ], 7);
        if ($rowLock) {
            $locker->commit();
        } else {
            $repository->unlockHandlerName($locker, 'accessLogCleanJob');
        }

        self::assertSame(['code' => 1_001_001_001], $this->finishChild($child));
        self::assertSame('accessLogCleanJob', self::make(JobService::class)->getJob($other)?->handlerName);
        self::assertSame('jobLogCleanJob', self::make(JobService::class)->getJob($id)?->handlerName);
    }

    /**
     * @return array{process: resource, stdout: resource, stderr: resource}
     */
    private function startChild(int $id, string $handler, string $name, float $startAt): array
    {
        $process = proc_open(
            [PHP_BINARY, dirname(__DIR__, 2) . '/fixtures/infra/job/save_child.php', (string) $id, $handler, $name, (string) $startAt],
            [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
            $pipes,
        );
        self::assertIsResource($process);
        fclose($pipes[0]);

        return ['process' => $process, 'stdout' => $pipes[1], 'stderr' => $pipes[2]];
    }

    /**
     * 等子进程结束，返回它输出的最后一行 JSON。
     *
     * @param array{process: resource, stdout: resource, stderr: resource} $child
     * @return array<string, mixed>
     */
    private function finishChild(array $child): array
    {
        $out = (string) stream_get_contents($child['stdout']);
        $err = (string) stream_get_contents($child['stderr']);
        fclose($child['stdout']);
        fclose($child['stderr']);
        self::assertSame(0, proc_close($child['process']), $out . $err);
        $lines = explode("\n", trim($out));
        $result = json_decode($lines[count($lines) - 1], true);
        self::assertIsArray($result, $out . $err);

        return $result;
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

    /** 是否有连接持有该处理器名锁，在测试自己的连接上查。 */
    private function lockHeld(string $handlerName): bool
    {
        return self::namedLockHeld(JobRepository::HANDLER_LOCK_PREFIX, $handlerName);
    }

    /** 断开连接的语句不等会话结束就返回，锁在服务端清理会话时才释放：最多等 10 秒。 */
    private function lockReleased(string $handlerName): bool
    {
        for ($i = 0; $i < 100; $i++) {
            if (!$this->lockHeld($handlerName)) {
                return true;
            }
            usleep(100_000);
        }

        return false;
    }

    private static function pdo(): PDOConnection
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
        self::assertCount(10_000, $service->getJobNextTimes($id, 10_000));
        self::assertCount(10_001, $service->getJobNextTimes($id, 10_001));
        try {
            $service->getJobNextTimes($id, -1);
            self::fail('负数 count 应按系统异常失败');
        } catch (\RuntimeException) {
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
}
