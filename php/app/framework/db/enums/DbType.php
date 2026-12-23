<?php

declare(strict_types=1);

namespace app\framework\db\enums;

/**
 * 数据库类型（DbTypeEnum），只对齐本端支持的 MySQL、PostgreSQL、SQL Server；取值是 ThinkORM 的连接类型（连接配置的 type）。
 */
final class DbType
{
    /** MySQL。 */
    public const string MY_SQL = 'mysql';
    /** PostgreSQL。 */
    public const string POSTGRE_SQL = 'pgsql';
    /** SQL Server。 */
    public const string SQL_SERVER = 'sqlsrv';
}
