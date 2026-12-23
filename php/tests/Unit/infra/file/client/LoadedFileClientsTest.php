<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\client;

use app\framework\redis\RedisConnection;
use app\infra\enums\FileStorage;
use app\infra\file\client\FileClientConfig;
use app\infra\file\client\LoadedFileClients;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;

/**
 * 配置删除后只有本实例构造过的客户端可用（Java FileClientFactoryImpl#clients）。整条链路由共用 E2E 的
 * test_deleted_config_keeps_used_client、test_deleted_config_without_client_fails 覆盖。
 */
final class LoadedFileClientsTest extends TestCase
{
    /** @var list<string> */
    private array $logs = [];

    public function testOnlyLoadedConfigInSameInstance(): void
    {
        $redis = self::redis();
        $clients = $this->clients($redis, 'web-1:100');
        self::assertFalse($clients->contains(7, self::config()));

        $clients->add(7, self::config());
        self::assertTrue($clients->contains(7, self::config()));
        self::assertFalse($clients->contains(8, self::config()));
        // 改过、但还没有构造过客户端的配置
        self::assertFalse($clients->contains(7, self::config(host: 'other.example')));
        // 重启后的同一台、另一台机器
        self::assertFalse($this->clients($redis, 'web-1:200')->contains(7, self::config()));
        self::assertFalse($this->clients($redis, 'web-2:100')->contains(7, self::config()));

        // 只改口令看不出来，由修改配置时清掉记录
        $clients->forget(7);
        self::assertFalse($clients->contains(7, self::config()));
        self::assertSame([], $this->logs);
    }

    public function testStoresNoConfigOrSecret(): void
    {
        $redis = self::redis();
        $this->clients($redis, 'web-1:100')->add(7, self::config());
        $stored = $redis->hashes;
        self::assertSame(['file_client:7'], array_keys($stored));
        self::assertMatchesRegularExpression('/\A[0-9a-f]{64}\z/', $stored['file_client:7']['web-1:100']);
        self::assertSame(['file_client:7' => 30 * 86400], $redis->ttl);

        // 指纹不能由口令算出，否则能拿来离线穷举
        $this->clients($redis, 'web-1:100')->add(7, self::config(password: 'changed'));
        self::assertSame($stored, $redis->hashes);
    }

    public function testRedisFailure(): void
    {
        $redis = self::redis();
        $redis->broken = true;
        $clients = $this->clients($redis, 'web-1:100');
        $clients->add(7, self::config());
        $clients->forget(7);
        self::assertSame(array_fill(0, 2, '记录文件客户端失败 {"configId":7,"exception":"RedisException"}'), $this->logs);

        $this->expectException(\RedisException::class);
        $clients->contains(7, self::config());
    }

    private static function config(string $host = 'ftp.example', string $password = 'secret'): FileClientConfig
    {
        return FileClientConfig::fromMap(FileStorage::FTP, (object) [
            'basePath' => '/data', 'domain' => 'http://cdn.example', 'host' => $host, 'port' => 21,
            'username' => 'u', 'password' => $password, 'mode' => 'Passive',
        ]);
    }

    private function clients(\Redis $redis, string $instance): LoadedFileClients
    {
        $logger = new class ($this->logs) extends AbstractLogger {
            /** @param list<string> $logs */
            public function __construct(private array &$logs) {}

            public function log(mixed $level, string|\Stringable $message, array $context = []): void
            {
                $this->logs[] = $message . ' ' . json_encode($context, JSON_THROW_ON_ERROR);
            }
        };

        return new LoadedFileClients(RedisConnection::of($redis), $logger, $instance);
    }

    private static function redis(): LoadedFileClientsRedis
    {
        return new LoadedFileClientsRedis();
    }
}

/**
 * 内存 Redis：只实现用到的 HSET、HGET、EXPIRE、DEL。
 */
final class LoadedFileClientsRedis extends \Redis
{
    /** @var array<string, array<string, string>> */
    public array $hashes = [];

    /** @var array<string, int> */
    public array $ttl = [];

    public bool $broken = false;

    public function __construct() {}

    public function hSet(string $key, mixed ...$fields_and_vals): int
    {
        $this->check();
        $this->hashes[$key][(string) $fields_and_vals[0]] = (string) $fields_and_vals[1];

        return 1;
    }

    public function hGet(string $key, string $member): mixed
    {
        $this->check();

        return $this->hashes[$key][$member] ?? false;
    }

    public function expire(string $key, int $timeout, ?string $mode = null): bool
    {
        $this->ttl[$key] = $timeout;

        return true;
    }

    /**
     * @param list<string>|string $key
     */
    public function del(array|string $key, string ...$other_keys): int
    {
        $this->check();
        foreach ((array) $key as $name) {
            unset($this->hashes[$name], $this->ttl[$name]);
        }

        return 1;
    }

    private function check(): void
    {
        if ($this->broken) {
            throw new \RedisException('connection lost');
        }
    }
}
