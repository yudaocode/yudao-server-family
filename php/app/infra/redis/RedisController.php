<?php

declare(strict_types=1);

namespace app\infra\redis;

use app\framework\redis\RedisConnection;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use think\Response;

final class RedisController
{
    public function __construct(private readonly RedisConnection $redis) {}

    /**
     * 获得 Redis 监控信息（RedisController#getRedisMonitorInfo）：依次执行 INFO、DBSIZE、INFO commandstats，Spring Data
     * Redis 把 INFO 的文本按 Properties#load 解析，info 按 Properties 的遍历顺序输出；任何一步失败按系统异常。
     */
    #[ResponseVO('array{info: array<string, string>, dbSize: int, commandStats: list<array{command: string, calls: int, usec: int}>}')]
    public function getRedisMonitorInfo(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        [$infoText, $dbSize, $statsText] = $this->redis->run(static function (\Redis $redis): array {
            $info = $redis->rawCommand('INFO');
            $dbSize = $redis->dbSize();
            $stats = $redis->rawCommand('INFO', 'commandstats');
            if (!is_string($info) || !is_int($dbSize) || !is_string($stats)) {
                throw new \RuntimeException('Redis 监控命令返回了意外的类型');
            }

            return [$info, $dbSize, $stats];
        });
        $info = new \stdClass();
        foreach (PropertiesUtils::load($infoText) as [$key, $value]) {
            $info->{$key} = $value;
        }

        return Responses::success([
            'info' => $info,
            'dbSize' => $dbSize,
            'commandStats' => RedisMonitor::buildCommandStats(PropertiesUtils::load($statsText)),
        ]);
    }
}
