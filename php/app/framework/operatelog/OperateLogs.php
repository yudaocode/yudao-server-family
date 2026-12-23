<?php

declare(strict_types=1);

namespace app\framework\operatelog;

use Psr\Log\LoggerInterface;

/**
 * 操作日志的派发（Java mzt-biz-log 在方法返回后异步写入）：业务 Service 在事务内只生成 OperateLogRecord，最外层
 * Service 在事务提交成功后调用 dispatch 写入；回滚时不写。写入失败只记日志，不影响已提交的业务结果（同 Go）。
 */
final class OperateLogs
{
    /**
     * 匿名请求不写：Java fillUserFields 留空 userId，异步写入违反 user_id 的 NOT NULL 而失败，不留记录。
     */
    public static function dispatch(
        OperateLogWriter $writer,
        LoggerInterface $logger,
        ?int $tenantId,
        OperateLogRequest $request,
        OperateLogRecord ...$records,
    ): void {
        if ($tenantId === null || $records === [] || $request->userId === 0) {
            return;
        }
        try {
            $writer->createOperateLogs($tenantId, $request, array_values($records));
        } catch (\Throwable $e) {
            // 只记异常类型，不带消息（消息里有整条 SQL 与参数值）
            $logger->error('写入操作日志失败', ['url' => $request->url, 'count' => count($records), 'exception' => $e::class]);
        }
    }
}
