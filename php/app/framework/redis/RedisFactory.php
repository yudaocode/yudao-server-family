<?php

declare(strict_types=1);

namespace app\framework\redis;

use app\framework\config\YudaoConfig;

/**
 * 按 YUDAO_REDIS_URL 建立 phpredis 连接。失败时只报下游错误分类，不回显地址与密码。
 */
final class RedisFactory
{
    public static function connect(YudaoConfig $config): \Redis
    {
        $redis = new \Redis();
        $target = $config->redis;
        try {
            $redis->connect($target['host'], $target['port'], 3.0);
            if ($target['password'] !== null && $target['password'] !== '') {
                $redis->auth($target['password']);
            }
            if ($target['database'] !== 0) {
                $redis->select($target['database']);
            }
        } catch (\RedisException $e) {
            throw new \RuntimeException('连接 Redis 失败', 0, $e);
        }

        return $redis;
    }
}
