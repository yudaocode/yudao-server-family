<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\db\enums\DbType;
use think\db\connector\Pgsql;

/**
 * openGauss 5.0 没有 ThinkORM 查询的 pg_attribute.attidentity。
 * 旧版目录只查 serial 关联的序列，PostgreSQL 10 起沿用驱动的 identity 判断。
 */
final class PostgresConnection extends Pgsql
{
    /** @param array<string, mixed> $config */
    public function __construct(array $config = [])
    {
        // DbManager 用类名选择连接器，查询构造器仍按 pgsql 解析。
        $config['type'] = DbType::POSTGRE_SQL;
        parent::__construct($config);
    }

    /** @return array<string, array<string, mixed>> */
    public function getFields(string $tableName): array
    {
        if (version_compare((string) $this->connect()->getAttribute(\PDO::ATTR_SERVER_VERSION), '10', '>=')) {
            return parent::getFields($tableName);
        }
        [$table] = explode(' ', $tableName);
        [$schema, $table] = str_contains($table, '.') ? explode('.', $table, 2) : ['public', $table];
        $sql = <<<'SQL'
            SELECT a.attname AS name,
                   CASE t.typname
                       WHEN 'int8' THEN 'bigint' WHEN 'int4' THEN 'integer' WHEN 'int2' THEN 'smallint'
                       WHEN 'bpchar' THEN 'char' WHEN 'float4' THEN 'float' WHEN 'float8' THEN 'double'
                       ELSE t.typname
                   END AS "type",
                   a.attnotnull AS "notnull", p.oid IS NOT NULL AS "primary",
                   pg_get_expr(d.adbin, d.adrelid) AS "default",
                   pg_get_serial_sequence(format('%I.%I', n.nspname, c.relname), a.attname) IS NOT NULL AS autoinc,
                   col_description(c.oid, a.attnum) AS "comment"
            FROM pg_attribute a
            JOIN pg_class c ON a.attrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            JOIN pg_type t ON a.atttypid = t.oid
            LEFT JOIN pg_attrdef d ON a.attrelid = d.adrelid AND a.attnum = d.adnum
            LEFT JOIN pg_constraint p ON a.attrelid = p.conrelid AND a.attnum = ANY(p.conkey) AND p.contype = 'p'
            WHERE c.relname = ? AND n.nspname = ? AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY a.attnum
            SQL;
        $rows = $this->getPDOStatement($sql, [$table, $schema])->fetchAll(\PDO::FETCH_ASSOC);

        return $this->fieldCase(array_column($rows, null, 'name'));
    }
}
