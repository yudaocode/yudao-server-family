<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 最外层事务：在同一个连接上开启、提交或回滚（php/AGENTS.md 第 7 节）。内层 Service 与 Repository 接收同一个连接，
 * 自己不开启事务（ThinkORM 在已有事务里再开启会变成保存点，家族首版不用保存点）。
 *
 * run() 正常返回表示提交成功；回滚或提交失败时抛出原异常，调用方不派发提交后的副作用。
 */
final class Transactions
{
    public const string READ_COMMITTED = 'READ COMMITTED';

    /**
     * isolation 不为 null 时只对本次事务设置隔离级别（`SET TRANSACTION ISOLATION LEVEL`）：MySQL 在开启前执行，对下一个
     * 事务生效一次；PostgreSQL 只能在事务里执行，开启后、第一条查询前执行；SQL Server 对整个会话生效，本来就是默认级别。
     *
     * @template T
     * @param \Closure(ConnectionInterface): T $callback
     * @return T
     */
    public static function run(ConnectionInterface $conn, \Closure $callback, ?string $isolation = null): mixed
    {
        if ($isolation !== null) {
            if ($isolation !== self::READ_COMMITTED || !$conn instanceof PDOConnection) {
                throw new \LogicException('不支持的隔离级别或连接类型：' . $isolation);
            }
            if (Db::isSqlServer($conn)) {
                // SQL Server 的 SET 经预处理执行时，语句返回后即失效
                $conn->connect()->exec('SET TRANSACTION ISOLATION LEVEL ' . $isolation);
            } elseif (!Db::isPostgres($conn)) {
                $conn->execute('SET TRANSACTION ISOLATION LEVEL ' . $isolation);
            }
        }
        $conn->startTrans();
        try {
            if ($isolation !== null && Db::isPostgres($conn) && $conn instanceof PDOConnection) {
                $conn->execute('SET TRANSACTION ISOLATION LEVEL ' . $isolation);
            }
            $result = $callback($conn);
        } catch (\Throwable $e) {
            try {
                $conn->rollback();
            } catch (\Throwable) {
                // 回滚失败时连接上的事务随连接关闭结束，保留原异常
            }

            throw $e;
        }
        $conn->commit();

        return $result;
    }
}
