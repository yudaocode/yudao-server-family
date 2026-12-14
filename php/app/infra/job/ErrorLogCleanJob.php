<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\job\JobHandler;
use app\infra\logger\ApiLogService;

/**
 * Java ErrorLogCleanJob：物理删除 14 天前的错误日志，每批 100 条，忽略租户。
 */
final class ErrorLogCleanJob implements JobHandler
{
    private const int RETAIN_DAY = 14;

    private const int DELETE_LIMIT = 100;

    public function __construct(private readonly ApiLogService $logs) {}

    public function name(): string
    {
        return 'errorLogCleanJob';
    }

    public function execute(?string $param): string
    {
        $count = $this->logs->cleanErrorLog(self::RETAIN_DAY, self::DELETE_LIMIT);

        return '定时执行清理错误日志数量 ' . $count . ' 个';
    }
}
