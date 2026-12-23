<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\db\enums\DbType;
use think\db\connector\Sqlsrv;

/** SQL Server 连接：加密选项同 mssql-jdbc，字段信息带上自增列与主键（ThinkORM 自带的查询读不到自增列）。 */
final class SqlServerConnection extends Sqlsrv
{
    /** @param array<string, mixed> $config */
    public function __construct(array $config = [])
    {
        // DbManager 用类名选择连接器，其余逻辑按 sqlsrv 判断。
        $config['type'] = DbType::SQL_SERVER;
        $config['builder'] = SqlServerBuilder::class;
        parent::__construct($config);
    }

    /** @param array<string, mixed> $config */
    protected function parseDsn(array $config): string
    {
        return self::dsn($config['hostname'], (int) $config['hostport'], $config['database'], $config['encrypt'] ? 'yes' : 'no', $config['trust_server_certificate']);
    }

    /** 连接超时 5 秒；encrypt 为 yes、no 或 strict。 */
    public static function dsn(string $host, int $port, string $database, string $encrypt, bool $trustServerCertificate): string
    {
        return 'sqlsrv:Server=tcp:' . $host . ',' . $port . ($database === '' ? '' : ';Database={' . str_replace('}', '}}', $database) . '}')
            . ';LoginTimeout=5;Encrypt=' . $encrypt . ';TrustServerCertificate=' . ($trustServerCertificate ? 'yes' : 'no');
    }

    /** @return array<string, array<string, mixed>> */
    public function getFields(string $tableName): array
    {
        [$table] = explode(' ', $tableName);
        $sql = <<<'SQL'
            SELECT c.name, t.name AS [type], CASE c.is_nullable WHEN 1 THEN 0 ELSE 1 END AS [notnull],
                   d.definition AS [default], c.is_identity AS autoinc,
                   CASE WHEN EXISTS (
                       SELECT 1 FROM sys.indexes i
                       JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id
                       WHERE i.object_id = c.object_id AND i.is_primary_key = 1 AND k.column_id = c.column_id
                   ) THEN 1 ELSE 0 END AS [primary]
            FROM sys.columns c
            JOIN sys.types t ON t.user_type_id = c.user_type_id
            LEFT JOIN sys.default_constraints d ON d.object_id = c.default_object_id
            WHERE c.object_id = OBJECT_ID(?)
            ORDER BY c.column_id
            SQL;
        $rows = $this->getPDOStatement($sql, [$table])->fetchAll(\PDO::FETCH_ASSOC);

        return $this->fieldCase(array_column($rows, null, 'name'));
    }
}
