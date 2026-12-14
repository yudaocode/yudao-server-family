<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\job\JobHandler;
use app\infra\logger\ApiLogService;

/**
 * Java AccessLogCleanJob：物理删除 14 天前的访问日志，每批 100 条，忽略租户。
 */
final class AccessLogCleanJob implements JobHandler
{
    private const int RETAIN_DAY = 14;

    private const int DELETE_LIMIT = 100;

    public function __construct(private readonly ApiLogService $logs) {}

    public function name(): string
    {
        return 'accessLogCleanJob';
    }

    public function execute(?string $param): string
    {
        $count = $this->logs->cleanAccessLog(self::RETAIN_DAY, self::DELETE_LIMIT);

        return '定时执行清理访问日志数量 ' . $count . ' 个';
    }
}
