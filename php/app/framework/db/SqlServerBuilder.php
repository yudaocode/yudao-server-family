<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\BaseQuery;
use think\db\builder\Sqlsrv;

/**
 * ThinkORM 自带的 SQL Server 语法忽略 lock()，没有排序时按 rand() 排。这里把锁写成表提示，分页用 OFFSET FETCH。
 */
final class SqlServerBuilder extends Sqlsrv
{
    protected $selectSql = 'SELECT%DISTINCT% %FIELD% FROM %TABLE%%LOCK%%JOIN%%WHERE%%GROUP%%HAVING%%ORDER%%LIMIT%%COMMENT%';

    // UPDATE、DELETE 不支持 limit：保留占位，误用时由数据库报语法错误，不会悄悄改到更多行
    protected $updateSql = 'UPDATE %TABLE% SET %SET%%WHERE%%LIMIT%%COMMENT%';

    protected $deleteSql = 'DELETE FROM %TABLE%%WHERE%%LIMIT%%COMMENT%';

    /** @param array<int|string, mixed> $order */
    protected function parseOrder(BaseQuery $query, array $order): string
    {
        return $order === [] ? '' : parent::parseOrder($query, $order);
    }

    protected function parseLimit(BaseQuery $query, string $limit): string
    {
        if ($limit === '') {
            return '';
        }
        $parts = explode(',', $limit);
        [$offset, $rows] = count($parts) > 1 ? $parts : ['0', $parts[0]];

        // OFFSET 必须跟在 ORDER BY 后面
        return ($query->getOption('order') ? '' : ' ORDER BY (SELECT NULL)')
            . ' OFFSET ' . (int) $offset . ' ROWS FETCH NEXT ' . (int) $rows . ' ROWS ONLY';
    }

    /** 更新锁（UPDLOCK）与共享锁相容，挡不住 Db::sharedLock 的读取，所以用排他锁。 */
    protected function parseLock(BaseQuery $query, bool|string $lock = false): string
    {
        return $lock === true ? ' WITH (XLOCK, ROWLOCK)' : parent::parseLock($query, $lock);
    }
}
