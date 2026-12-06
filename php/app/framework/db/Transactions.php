<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\ConnectionInterface;

/**
 * 最外层事务：在同一个连接上开启、提交或回滚（php/AGENTS.md 第 7 节）。内层 Service 与 Repository 接收同一个连接，
 * 自己不开启事务（ThinkORM 在已有事务里再开启会变成保存点，家族首版不用保存点）。
 *
 * run() 正常返回表示提交成功；回滚或提交失败时抛出原异常，调用方不派发提交后的副作用。
 */
final class Transactions
{
    /**
     * @template T
     * @param \Closure(ConnectionInterface): T $callback
     * @return T
     */
    public static function run(ConnectionInterface $conn, \Closure $callback): mixed
    {
        $conn->startTrans();
        try {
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
