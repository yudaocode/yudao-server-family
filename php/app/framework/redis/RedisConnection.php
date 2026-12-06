<?php

declare(strict_types=1);

namespace app\framework\redis;

use app\framework\config\YudaoConfig;

/**
 * 按需建立的 Redis 连接：第一次真正用到 Redis 时才连接，之后在同一请求（或同一常驻进程）里复用。
 *
 * 不用 Redis 的路径（租户查询、令牌校验、权限信息）不受 Redis 故障影响。需要 Redis 的路径各自决定失败行为：
 * 验证码按系统异常失败；令牌缓存的写入、删除失败只记日志（鉴权以数据库为准）。命令抛出 \RedisException 后丢弃连接，
 * 下次使用时重连。
 */
final class RedisConnection
{
    public function __construct(
        private readonly ?YudaoConfig $config,
        private ?\Redis $redis = null,
    ) {}

    /**
     * 用已有的连接构造（测试替身）。
     */
    public static function of(\Redis $redis): self
    {
        return new self(null, $redis);
    }

    /**
     * 执行一组 Redis 命令；连接失败抛 \RuntimeException（不带地址与密码），命令失败时丢弃连接后原样抛出。
     *
     * @template T
     * @param \Closure(\Redis): T $command
     * @return T
     */
    public function run(\Closure $command): mixed
    {
        $redis = $this->connection();
        try {
            return $command($redis);
        } catch (\RedisException $e) {
            if ($this->config !== null) {
                $this->redis = null;
            }

            throw $e;
        }
    }

    private function connection(): \Redis
    {
        if ($this->redis !== null) {
            return $this->redis;
        }
        if ($this->config === null) {
            throw new \LogicException('RedisConnection 没有连接配置');
        }

        return $this->redis = RedisFactory::connect($this->config);
    }
}
