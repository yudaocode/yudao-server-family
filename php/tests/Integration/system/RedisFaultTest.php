<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\captcha\CaptchaEngine;
use app\framework\captcha\CaptchaStore;
use app\framework\config\YudaoConfig;
use app\framework\redis\RedisConnection;
use app\framework\security\SecurityBackend;
use app\framework\tenant\TenantScope;
use app\system\oauth2\OAuth2TokenService;
use app\system\security\SystemSecurityBackend;
use app\system\tenant\TenantService;
use Psr\Log\AbstractLogger;
use Psr\Log\LoggerInterface;
use tests\Integration\IntegrationTestCase;
use think\Container;
use think\db\ConnectionInterface;

/**
 * Redis 不可用（本机没有监听的端口）、数据库正常时各路径的失败行为：
 * - 租户查询、令牌校验只查库，照常工作；
 * - 签发、撤销令牌照常生效，Redis 缓存的写入、删除失败只记日志，日志不带密码；
 * - 验证码离不开 Redis，按异常失败（HTTP 层是 500 系统异常）。
 */
final class RedisFaultTest extends IntegrationTestCase
{
    private const string PASSWORD = 'it-redis-secret';

    public function testDatabasePathsSurviveRedisOutage(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-redis-fault-' . $suffix);
        $user = self::createUser($tenant, 'itfault' . $suffix, 'pass1234');
        $logger = new class extends AbstractLogger {
            /** @var list<string> */
            public array $records = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->records[] = $level . ' ' . $message . ' ' . json_encode($context, JSON_UNESCAPED_UNICODE);
            }
        };
        $container = self::faultyContainer($logger);

        $tenants = $container->make(TenantService::class);
        self::assertInstanceOf(TenantService::class, $tenants);
        self::assertSame($tenant, $tenants->getTenantByName('it-redis-fault-' . $suffix)?->id);

        $tokens = $container->make(OAuth2TokenService::class);
        self::assertInstanceOf(OAuth2TokenService::class, $tokens);
        $created = $tokens->createAccessToken(TenantScope::of($tenant), $user, 2, 'default', null);

        $backend = $container->make(SecurityBackend::class);
        self::assertInstanceOf(SecurityBackend::class, $backend);
        self::assertSame($user, $backend->checkAccessToken($created->accessToken)->id);

        self::assertSame($created->accessToken, $tokens->removeAccessToken(TenantScope::of($tenant), $created->accessToken, null)?->accessToken);

        $joined = implode("\n", $logger->records);
        self::assertStringContainsString('写入访问令牌缓存失败，令牌已生效', $joined);
        self::assertStringContainsString('清理访问令牌缓存失败', $joined);
        self::assertStringNotContainsString(self::PASSWORD, $joined);
    }

    public function testCaptchaFailsWithoutRedis(): void
    {
        $engine = new CaptchaEngine('blockPuzzle', '芋道源码', new CaptchaStore(new RedisConnection(self::faultyConfig())));
        foreach ([static fn() => $engine->get(), static fn() => $engine->verification(str_repeat('a', 40))] as $call) {
            try {
                $call();
                self::fail('Redis 不可用时验证码应当失败');
            } catch (\RuntimeException $e) {
                self::assertSame('连接 Redis 失败', $e->getMessage());
            }
        }
    }

    private static function faultyConfig(): YudaoConfig
    {
        $database = getenv('YUDAO_TEST_DATABASE_URL');
        assert(is_string($database));

        // 端口 1 没有监听：连接立即被拒绝
        return YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => $database,
            'YUDAO_REDIS_URL' => 'redis://:' . self::PASSWORD . '@127.0.0.1:1/0',
            'YUDAO_TIME_ZONE' => 'Asia/Shanghai',
        ]);
    }

    private static function faultyContainer(LoggerInterface $logger): Container
    {
        $config = self::faultyConfig();
        $container = new Container();
        $container->instance(YudaoConfig::class, $config);
        $container->instance(ConnectionInterface::class, self::conn());
        $container->instance(RedisConnection::class, new RedisConnection($config));
        $container->instance(LoggerInterface::class, $logger);
        $container->bind(SecurityBackend::class, SystemSecurityBackend::class);

        return $container;
    }
}
