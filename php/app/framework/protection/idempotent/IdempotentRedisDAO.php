<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\redis\RedisConnection;

/**
 * 幂等的 Redis 访问，对应 Java IdempotentRedisDAO。
 *
 * KEY 格式：`idempotent:{key}`，VALUE 为空串，过期时间由调用方决定。
 * Java 用 Spring setIfAbsent（SET NX，秒级单位按秒、更小的单位按毫秒）；这里统一用 SET NX PX 毫秒，效果相同。
 */
final class IdempotentRedisDAO
{
    public const string KEY_PREFIX = 'idempotent:';

    public function __construct(private readonly RedisConnection $redis) {}

    public static function formatKey(string $key): string
    {
        return self::KEY_PREFIX . $key;
    }

    /**
     * 不存在才写入，成功为 true；已存在为 false。
     */
    public function setIfAbsent(string $key, int $timeoutMillis): bool
    {
        $redisKey = self::formatKey($key);
        $result = $this->redis->run(static fn(\Redis $redis): mixed => $redis->set($redisKey, '', ['nx', 'px' => $timeoutMillis]));

        return $result === true;
    }

    public function delete(string $key): void
    {
        $redisKey = self::formatKey($key);
        $this->redis->run(static fn(\Redis $redis): mixed => $redis->del($redisKey));
    }
}
