<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\db\Db;
use app\framework\job\JobExecution;
use app\infra\enums\JobLogStatus;
use app\infra\job\JobLogRepository;
use app\system\job\DemoJob;
use app\system\tenant\TenantRepository;
use app\system\user\AdminUserRepository;
use PHPUnit\Framework\Attributes\DataProvider;
use Psr\Log\AbstractLogger;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;

/**
 * demoJob 的三条分支在真库上的结果（33144e8 PHP 执行清单 R1-GLM-01/03）：
 * - 执行进程（yudao:job-run）跑 demoJob 时收到终止信号：另一条连接锁住 demoJob 要读的表，让执行进程卡在查询上，再向它发
 *   SIGTERM / SIGINT。终止只能记一行失败日志（JobTerminatedException），不能被 demoJob 的单租户兜底吞掉记成成功，进程按信号
 *   正常退出（退出码 0）。不加锁的一次作对照，正常成功。
 * - 普通的单租户异常（锁等待超时）：每个租户记一条错误日志、值为根因文案，其余租户照常，处理器正常返回。
 * - 没有未删除的租户：返回 null。
 */
final class DemoJobTest extends IntegrationTestCase
{
    private const string TERMINATED = 'JobTerminatedException: 执行进程收到终止信号，处理器被中断';

    private int $jobId = 0;

    protected function setUp(): void
    {
        $this->jobId = 940_000_000 + random_int(0, 9_999_999);
    }

    protected function tearDown(): void
    {
        Db::table(self::conn(), JobLogRepository::TABLE)->where('job_id', '=', $this->jobId)->delete();
    }

    /**
     * @return array<string, array{?string, int}>
     */
    public static function terminationCases(): array
    {
        return [
            '不加锁正常完成' => [null, 0],
            '读租户列表时终止' => ['system_tenant', SIGTERM],
            '统计某个租户时终止' => ['system_users', SIGTERM],
            '统计某个租户时中断' => ['system_users', SIGINT],
        ];
    }

    #[DataProvider('terminationCases')]
    public function testTerminationIsRecordedAsFailure(?string $table, int $signal): void
    {
        $database = (string) getenv('YUDAO_TEST_DATABASE_URL');
        self::assertGreaterThan(1, self::tenantCount(), '需要多个租户才能区分"终止后不再统计后续租户"');

        $locker = self::newConnection();
        if ($table !== null) {
            self::lock($locker, $table);
        }
        $process = proc_open(
            [PHP_BINARY, 'think', 'yudao:job-run'],
            [['pipe', 'r'], ['pipe', 'w'], ['pipe', 'w']],
            $pipes,
            dirname(__DIR__, 3),
            ['YUDAO_DATABASE_URL' => $database, 'YUDAO_REDIS_URL' => (string) getenv('YUDAO_TEST_REDIS_URL'), 'PATH' => (string) getenv('PATH')],
        );
        self::assertIsResource($process);
        fwrite($pipes[0], (new JobExecution($this->jobId, 'demoJob', null, 2, 100, false))->toJson());
        fclose($pipes[0]);

        $blocked = false;
        try {
            if ($table !== null) {
                $blocked = self::waitForLockWait($table);
                if ($blocked) {
                    self::assertTrue(proc_terminate($process, $signal));
                    // 让信号先到达执行进程，再放开锁
                    usleep(150_000);
                }
            }
        } finally {
            if ($table !== null) {
                self::unlock($locker);
            }
            $locker->close();
        }
        $output = stream_get_contents($pipes[1]) . stream_get_contents($pipes[2]);
        fclose($pipes[1]);
        fclose($pipes[2]);
        $exit = proc_close($process);

        $rows = Db::table(self::conn(), JobLogRepository::TABLE)->where('job_id', '=', $this->jobId)->order('id')->select()->toArray();
        if ($table !== null) {
            self::assertTrue($blocked, '执行进程没有卡在 ' . $table . ' 的锁上');
        }
        self::assertSame(0, $exit, '执行进程输出：' . $output);
        self::assertCount(1, $rows, '终止不重试，只记一行');
        self::assertNotNull($rows[0]['end_time']);
        if ($table === null) {
            self::assertSame(JobLogStatus::SUCCESS, (int) $rows[0]['status']);

            return;
        }
        self::assertSame([JobLogStatus::FAILURE, self::TERMINATED], [(int) $rows[0]['status'], $rows[0]['result']]);
    }

    public function testTenantFailureIsLoggedAndOtherTenantsContinue(): void
    {
        $tenants = self::tenantCount();
        self::assertGreaterThan(1, $tenants);
        $conn = self::newConnection();
        // 锁等待很快超时：每个租户的统计都报普通的数据库异常。SQL Server 的 SET 经预处理执行时返回后即失效，直接执行
        $conn->connect()->exec(match (true) {
            // openGauss 没有 lock_timeout；只有等锁的统计语句会超过 1 秒
            self::isPostgres() => "SET statement_timeout = '1s'",
            self::isSqlServer() => 'SET LOCK_TIMEOUT 200',
            default => 'SET SESSION lock_wait_timeout = 1',
        });
        $logger = new class extends AbstractLogger {
            /** @var list<array{string, string}> */
            public array $records = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->records[] = [(string) $level, (string) $message];
            }
        };
        $job = new DemoJob($conn, self::make(TenantRepository::class), self::make(AdminUserRepository::class), $logger);

        $locker = self::newConnection();
        self::lock($locker, 'system_users');
        try {
            $result = $job->execute(null);
        } finally {
            self::unlock($locker);
            $locker->close();
            $conn->close();
        }

        self::assertIsString($result);
        $values = json_decode($result, true, flags: JSON_THROW_ON_ERROR);
        self::assertIsArray($values);
        self::assertCount($tenants, $values, '每个租户都有结果，没有因第一个租户出错而中断');
        foreach ($values as $tenantId => $value) {
            self::assertIsString($value);
            self::assertStringContainsString('SQLSTATE', $value, '租户 ' . $tenantId . ' 的值是根因文案');
        }
        self::assertCount($tenants, $logger->records);
        foreach ($logger->records as [$level, $message]) {
            self::assertSame('error', $level);
            self::assertMatchesRegularExpression('/^\[execute\]\[租户\(\d+\) 执行 Job 发生异常$/u', $message);
        }
    }

    public function testNoTenantReturnsNull(): void
    {
        $conn = self::newConnection();
        $logger = new class extends AbstractLogger {
            /** @var list<string> */
            public array $records = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->records[] = $level . ' ' . $message;
            }
        };
        $job = new DemoJob($conn, self::make(TenantRepository::class), self::make(AdminUserRepository::class), $logger);
        $conn->startTrans();
        try {
            Db::table($conn, 'system_tenant')->where('deleted', '=', 0)->update(['deleted' => 1]);
            self::assertNull($job->execute(null));
        } finally {
            $conn->rollback();
            $conn->close();
        }
        self::assertSame([], $logger->records);
    }

    private static function tenantCount(): int
    {
        return Db::table(self::conn(), 'system_tenant')->where('deleted', '=', 0)->count();
    }

    private static function lock(PDOConnection $locker, string $table): void
    {
        if (self::isPostgres()) {
            $locker->startTrans();
            $locker->execute("LOCK TABLE {$table} IN ACCESS EXCLUSIVE MODE");
        } elseif (self::isSqlServer()) {
            $locker->startTrans();
            $locker->query("SELECT TOP 1 id FROM {$table} WITH (TABLOCKX, HOLDLOCK)");
        } else {
            $locker->execute("LOCK TABLES {$table} WRITE");
        }
    }

    private static function unlock(PDOConnection $locker): void
    {
        if (self::isPostgres() || self::isSqlServer()) {
            $locker->commit();
        } else {
            $locker->execute('UNLOCK TABLES');
        }
    }

    private static function waitForLockWait(string $table): bool
    {
        $sql = match (true) {
            // openGauss 的 pg_stat_activity 没有 wait_event_type，按没有授予的锁查
            self::isPostgres() => 'SELECT a.query FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid '
                . 'WHERE a.datname = current_database() AND a.pid <> pg_backend_pid() AND NOT l.granted AND a.query ILIKE ?',
            self::isSqlServer() => 'SELECT t.text FROM sys.dm_exec_requests r CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t '
                . "WHERE r.database_id = DB_ID() AND r.session_id <> @@SPID AND r.wait_type LIKE 'LCK%' AND t.text LIKE ?",
            default => "SELECT INFO FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND STATE LIKE 'Waiting%lock%' AND INFO LIKE ?",
        };
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);
        $deadline = microtime(true) + 7;
        do {
            if ($conn->query($sql, ['%' . $table . '%']) !== []) {
                return true;
            }
            usleep(50_000);
        } while (microtime(true) < $deadline);

        return false;
    }
}
