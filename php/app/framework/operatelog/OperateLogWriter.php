<?php

declare(strict_types=1);

namespace app\framework\operatelog;

/**
 * 写入操作日志，由 system 的操作日志服务实现（容器绑定见 app/provider.php）。
 */
interface OperateLogWriter
{
    /**
     * @param list<OperateLogRecord> $records
     */
    public function createOperateLogs(int $tenantId, OperateLogRequest $request, array $records): void;
}
