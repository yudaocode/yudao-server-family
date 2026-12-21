<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\redis\RedisConnection;

/** 同一处理器的执行锁与各任务的计划时刻使用同一个 Redis 哈希标签。 */
final readonly class JobLease
{
    private const int TTL_MILLIS = 30_000;

    private string $prefix;

    public function __construct(private RedisConnection $redis, string $handler, public string $token)
    {
        $this->prefix = 'job:{' . $handler . '}:';
    }

    /** 手动触发只取执行锁。Cron 即便遇到忙锁也记录本次计划时刻，防止其它节点补跑。 */
    public function claim(int $id, ?int $planned): string
    {
        $args = [$this->prefix . $id . ':last', $this->prefix . 'lock', $planned ?? 'manual', $this->token, self::TTL_MILLIS, 5];
        $result = $this->redis->run(static fn(\Redis $client): mixed => $client->eval((string) file_get_contents(__DIR__ . '/claim.lua'), $args, 2));
        if (!is_string($result)) {
            throw new \RuntimeException('Redis 认领任务失败');
        }

        return $result;
    }

    public function renew(): bool
    {
        return $this->owner(self::TTL_MILLIS);
    }

    public function release(): bool
    {
        return $this->owner('release');
    }

    private function owner(int|string $action): bool
    {
        $args = [$this->prefix . 'lock', $this->token, $action];

        return $this->redis->run(static fn(\Redis $client): mixed => $client->eval((string) file_get_contents(__DIR__ . '/owner.lua'), $args, 1)) === 1;
    }
}
