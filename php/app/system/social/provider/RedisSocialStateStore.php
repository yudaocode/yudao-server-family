<?php

declare(strict_types=1);

namespace app\system\social\provider;

use app\framework\redis\RedisConnection;

/**
 * Redis 版 state 存储：`social_auth_state:{state}`，24 小时过期（yaml justauth.cache.prefix、timeout）。签发用 SET 覆盖并
 * 重置有效期（同 Java AuthStateRedisCache）；消费用 Lua 比较并删除，并发的同一 state 只有一个请求取到。
 */
final class RedisSocialStateStore implements SocialStateStore
{
    public const string KEY_PREFIX = 'social_auth_state:';
    public const int TTL_SECONDS = 86400;

    private const string CONSUME_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end";

    public function __construct(private readonly RedisConnection $redis) {}

    public function save(string $state, string $binding): void
    {
        $this->redis->run(static function (\Redis $redis) use ($state, $binding): void {
            if ($redis->setex(self::KEY_PREFIX . $state, self::TTL_SECONDS, $binding) !== true) {
                throw new \RuntimeException('写入社交授权 state 失败');
            }
        });
    }

    public function consume(string $state, string $binding): bool
    {
        return $this->redis->run(static function (\Redis $redis) use ($state, $binding): bool {
            $redis->clearLastError();
            $deleted = $redis->eval(self::CONSUME_SCRIPT, [self::KEY_PREFIX . $state, $binding], 1);
            if ($deleted === false && $redis->getLastError() !== null) {
                throw new \RuntimeException('执行 Redis 脚本失败');
            }

            return (int) $deleted === 1;
        });
    }
}
