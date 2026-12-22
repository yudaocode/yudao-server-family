<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\redis\RedisConnection;

/** 同一处理器的执行锁与各任务的计划时刻使用同一个 Redis 哈希标签。 */
final readonly class JobLease
{
    public const int TTL_MILLIS = 30_000;

    /** 计划时刻的认领窗口（秒）：Redis 时钟超过计划时刻这么久后不再认领，不补跑。 */
    public const int FIRE_WINDOW_SECONDS = 5;

    private string $prefix;

    public function __construct(private RedisConnection $redis, string $handler, public string $token)
    {
        $this->prefix = 'job:{' . $handler . '}:';
    }

    /**
     * 手动触发只取执行锁。Cron 即便遇到忙锁也记录本次计划时刻，防止其它节点补跑。
     *
     * @return string ok 取得执行锁，busy 执行锁被占用，duplicate 该计划时刻已被认领，early、expired 计划时刻按 Redis 时钟尚早、已过认领窗口
     */
    public function claim(int $id, ?int $planned): string
    {
        $args = [$this->prefix . $id . ':last', $this->prefix . 'lock', $planned ?? 'manual', $this->token, self::TTL_MILLIS, self::FIRE_WINDOW_SECONDS];
        $result = $this->redis->run(static fn(\Redis $client): mixed => $client->eval((string) file_get_contents(__DIR__ . '/claim.lua'), $args, 2));
        if (!is_string($result)) {
            throw new \RuntimeException('Redis 认领任务失败');
        }

        return $result;
    }

    /** false 表示锁已经不在本次执行手里；无法确认（Redis 故障）时抛异常。 */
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
        $result = $this->redis->run(static fn(\Redis $client): mixed => $client->eval((string) file_get_contents(__DIR__ . '/owner.lua'), $args, 1));
        if (!is_int($result)) {
            throw new \RuntimeException('Redis 续租或释放任务失败');
        }

        return $result === 1;
    }
}
