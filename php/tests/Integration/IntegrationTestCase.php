<?php

declare(strict_types=1);

namespace tests\Integration;

use app\framework\apilog\ApiLogWriter;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\Db;
use app\framework\job\JobHandlerRegistry;
use app\framework\operatelog\OperateLogWriter;
use app\framework\redis\RedisConnection;
use app\framework\redis\RedisFactory;
use app\framework\security\SecurityBackend;
use app\infra\job\AccessLogCleanJob;
use app\infra\job\ErrorLogCleanJob;
use app\infra\job\JobLogCleanJob;
use app\infra\logger\ApiLogService;
use app\system\logger\OperateLogService;
use app\system\security\SystemSecurityBackend;
use PHPUnit\Framework\TestCase;
use Psr\Log\LoggerInterface;
use Psr\Log\NullLogger;
use think\Container;
use think\db\ConnectionInterface;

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
            JobHandlerRegistry::class => static fn(JobLogCleanJob $jobLog, AccessLogCleanJob $accessLog, ErrorLogCleanJob $errorLog): JobHandlerRegistry => new JobHandlerRegistry([
                $jobLog,
                $accessLog,
                $errorLog,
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

    protected static function suffix(): string
    {
        return bin2hex(random_bytes(4));
    }

    /**
     * 现场建租户（套餐 0 即系统租户），返回编号。
     */
    protected static function createTenant(string $name, int $status = 0): int
    {
        return (int) Db::table(self::conn(), 'system_tenant')->insertGetId([
            'name' => $name, 'contact_name' => 'it', 'status' => $status, 'websites' => '', 'package_id' => 0,
            'expire_time' => '2099-01-01 00:00:00', 'account_count' => 100,
        ]);
    }

    protected static function createUser(int $tenantId, string $username, string $password, int $status = 0): int
    {
        return (int) Db::table(self::conn(), 'system_users')->insertGetId([
            'username' => $username, 'password' => password_hash($password, PASSWORD_BCRYPT, ['cost' => 4]),
            'nickname' => $username, 'status' => $status, 'tenant_id' => $tenantId,
        ]);
    }
}
