<?php

declare(strict_types=1);

namespace tests\Integration;

use app\framework\apilog\ApiLogWriter;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\Db;
use app\framework\db\NamedLock;
use app\framework\job\JobHandlerRegistry;
use app\framework\operatelog\OperateLogWriter;
use app\framework\redis\RedisConnection;
use app\framework\redis\RedisFactory;
use app\framework\security\SecurityBackend;
use app\infra\job\AccessLogCleanJob;
use app\infra\job\ErrorLogCleanJob;
use app\infra\job\JobLogCleanJob;
use app\infra\logger\ApiLogService;
use app\system\job\DemoJob;
use app\system\job\TokenCleanJob;
use app\system\logger\OperateLogService;
use app\system\security\SystemSecurityBackend;
use PHPUnit\Framework\TestCase;
use Psr\Log\LoggerInterface;
use Psr\Log\NullLogger;
use think\Container;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 真库集成测试的基类：只读取 YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL（本轮专用库），缺少时报错退出，
 * 不回退到 YUDAO_DATABASE_URL 或其它库。服务由 ThinkPHP 容器按构造函数自动装配，与 FPM 用同一份绑定方式。
 */
abstract class IntegrationTestCase extends TestCase
{
    private static ?Container $container = null;

    protected static function container(): Container
    {
        if (self::$container !== null) {
            return self::$container;
        }
        $database = getenv('YUDAO_TEST_DATABASE_URL');
        $redis = getenv('YUDAO_TEST_REDIS_URL');
        if (!is_string($database) || $database === '' || !is_string($redis) || $redis === '') {
            throw new \RuntimeException('集成测试需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL（本轮专用库），请通过 e2e/php/run.sh --integration 运行');
        }
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => $database,
            'YUDAO_REDIS_URL' => $redis,
            'YUDAO_TIME_ZONE' => 'Asia/Shanghai',
        ]);
        date_default_timezone_set($config->timeZone);
        $container = new Container();
        $container->instance(YudaoConfig::class, $config);
        $container->instance(ConnectionInterface::class, ConnectionFactory::connect($config));
        $container->instance(\Redis::class, RedisFactory::connect($config));
        $container->instance(RedisConnection::class, new RedisConnection($config));
        $container->instance(LoggerInterface::class, new NullLogger());
        // framework 接口的实现，同 app/provider.php
        $container->bind([
            SecurityBackend::class => SystemSecurityBackend::class,
            OperateLogWriter::class => OperateLogService::class,
            ApiLogWriter::class => ApiLogService::class,
            JobHandlerRegistry::class => static fn(JobLogCleanJob $jobLog, AccessLogCleanJob $accessLog, ErrorLogCleanJob $errorLog, TokenCleanJob $tokenClean, DemoJob $demo): JobHandlerRegistry => new JobHandlerRegistry([
                $jobLog,
                $accessLog,
                $errorLog,
                $tokenClean,
                $demo,
            ]),
        ]);

        return self::$container = $container;
    }

    /**
     * @template T of object
     * @param class-string<T> $class
     * @return T
     */
    protected static function make(string $class): object
    {
        $instance = self::container()->make($class);
        assert($instance instanceof $class);

        return $instance;
    }

    protected static function conn(): ConnectionInterface
    {
        return self::make(ConnectionInterface::class);
    }

    protected static function redis(): \Redis
    {
        return self::make(\Redis::class);
    }

    protected static function isPostgres(): bool
    {
        return Db::isPostgres(self::conn());
    }

    protected static function isSqlServer(): bool
    {
        return Db::isSqlServer(self::conn());
    }

    /** 把 deleted 读成整数的 SQL 表达式：MySQL 为 bit(1)，PostgreSQL 为 int2，SQL Server 为 bit。 */
    protected static function deletedAsInt(): string
    {
        return self::isPostgres() || self::isSqlServer() ? 'CAST(deleted AS INTEGER)' : 'CAST(deleted AS SIGNED)';
    }

    /**
     * 只在 MySQL 上运行的用例：其它库按跳过记录原因（汇报分别计数）。
     */
    protected static function onlyMySql(string $reason): void
    {
        if (self::isPostgres() || self::isSqlServer()) {
            self::markTestSkipped('只在 MySQL 运行：' . $reason);
        }
    }

    /**
     * 本轮专用库上的另一个连接（与 FPM 一样不断线重连）。
     */
    protected static function newConnection(): PDOConnection
    {
        $conn = ConnectionFactory::connect(self::make(YudaoConfig::class));
        self::assertInstanceOf(PDOConnection::class, $conn);

        return $conn;
    }

    /**
     * 是否有连接持有该命名锁（NamedLock）：MySQL `IS_USED_LOCK`，PostgreSQL 查 pg_locks 里本库已授予的 advisory 锁，
     * SQL Server 查 sys.dm_tran_locks（只显示锁名的前 32 个字符，需要 VIEW SERVER STATE）。
     */
    protected static function namedLockHeld(string $prefix, string $key): bool
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);
        if (self::isSqlServer()) {
            return (int) $conn->query("SELECT COUNT(*) AS held FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION' AND request_status = 'GRANT' "
                . "AND resource_database_id = DB_ID() AND CHARINDEX('[' + CAST(? AS nvarchar(32)) + ']', resource_description) > 0", [substr($prefix . sha1($key), 0, 32)])[0]['held'] > 0;
        }
        $sql = self::isPostgres()
            ? 'WITH k AS (SELECT ' . NamedLock::postgresKey($conn) . " AS v) SELECT COUNT(*) AS held FROM pg_locks l, k WHERE l.locktype = 'advisory' "
                . 'AND l.granted AND l.objsubid = 1 AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database()) '
                . 'AND CAST(l.classid AS BIGINT) = ((k.v >> 32) & 4294967295) AND CAST(l.objid AS BIGINT) = (k.v & 4294967295)'
            : 'SELECT IS_USED_LOCK(' . NamedLock::MYSQL_NAME . ') IS NOT NULL AS held';

        return (int) ($conn->query($sql, [$prefix, $key])[0]['held'] ?? 0) > 0;
    }

    protected static function suffix(): string
    {
        return bin2hex(random_bytes(4));
    }

    /**
     * 现场建租户（套餐 0 即系统租户），返回编号。system_tenant.creator 为 NOT NULL，而 Db::insert 不带操作人时照
     * DefaultDBFieldHandler 写 SQL NULL（生产上建租户必有登录用户），夹具显式写列默认值 ''。
     */
    protected static function createTenant(string $name, int $status = 0): int
    {
        return Db::insert(self::conn(), 'system_tenant', [
            'creator' => '', 'name' => $name, 'contact_name' => 'it', 'status' => $status, 'websites' => '', 'package_id' => 0,
            'expire_time' => '2099-01-01 00:00:00', 'account_count' => 100,
        ]);
    }

    protected static function createUser(int $tenantId, string $username, string $password, int $status = 0): int
    {
        return Db::insert(self::conn(), 'system_users', [
            'username' => $username, 'password' => password_hash($password, PASSWORD_BCRYPT, ['cost' => 4]),
            'nickname' => $username, 'status' => $status, 'tenant_id' => $tenantId,
        ]);
    }
}
