<?php

declare(strict_types=1);

namespace app\framework\redis;

use app\framework\config\YudaoConfig;

/**
 * 按 YUDAO_REDIS_URL 建立 phpredis 连接：连接、读取各 3 秒超时；connect、auth、select 任一返回 false 或抛异常都按
 * 连接失败处理。URL 带用户名时按 ACL（用户名、密码）认证。失败时只报下游错误分类，不回显地址与密码。
 */
final class RedisFactory
{
    private const float TIMEOUT_SECONDS = 3.0;

    public static function connect(YudaoConfig $config): \Redis
    {
        $redis = new \Redis();
        $target = $config->redis;
        try {
            if (!$redis->connect($target['host'], $target['port'], self::TIMEOUT_SECONDS, null, 0, self::TIMEOUT_SECONDS)) {
                throw new \RuntimeException('连接 Redis 失败');
            }
            $password = $target['password'];
            if ($password !== null && $password !== '') {
                $user = $target['user'];
                if (!$redis->auth($user !== null && $user !== '' ? [$user, $password] : $password)) {
                    throw new \RuntimeException('Redis 认证失败');
                }
            }
            if ($target['database'] !== 0 && !$redis->select($target['database'])) {
                throw new \RuntimeException('选择 Redis 库失败');
            }
        } catch (\RedisException $e) {
            throw new \RuntimeException('连接 Redis 失败', 0, $e);
        }

        return $redis;
    }
}
