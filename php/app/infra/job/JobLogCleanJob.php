<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\job\JobHandler;

/**
 * Java JobLogCleanJob：物理删除 14 天前的执行日志，每批 100 条，忽略租户。
 */
final class JobLogCleanJob implements JobHandler
{
    private const int RETAIN_DAY = 14;

    private const int DELETE_LIMIT = 100;

    public function __construct(private readonly JobLogService $logs) {}

    public function name(): string
    {
        return 'jobLogCleanJob';
    }

    public function execute(?string $param): string
    {
        $count = $this->logs->cleanJobLog(self::RETAIN_DAY, self::DELETE_LIMIT);

        return '定时执行清理定时任务日志数量 ' . $count . ' 个';
    }
}
