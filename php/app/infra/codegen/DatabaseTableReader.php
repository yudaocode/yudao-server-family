<?php

declare(strict_types=1);

namespace app\infra\codegen;

/**
 * 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData；
 * 同 Go `infra/codegen/meta.go`）。
 *
 * MySQL 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
 * tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）
 * 换算；对照是 Java 读取同一批 MySQL 8.4 表的实测（e2e/go/fixtures/codegen_mysql_meta.json）。PostgreSQL 数据源在双库
 * 阶段实跑验收后接入，在此之前按系统异常处理。
 */
final class DatabaseTableReader
{
    /** 列表时排除的表名（Java StrategyConfig.addExclude）：工作流、定时任务、Oracle 系统表与带 `$` 的表。 */
    public const array EXCLUDE_TABLES = [
        'ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+',
        'IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+',
        '[\S\s]+\$[\S\s]+|[\S\s]+\$',
    ];

    /**
     * @param \Closure(string, list<mixed>): list<array<string, mixed>> $query 在数据源连接上执行查询
     * @param string $driver PDO 驱动名（mysql、pgsql）
     */
    public function __construct(
        private readonly \Closure $query,
        private readonly string $driver,
    ) {}

    /**
     * DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读取字段）。
     *
     * @return list<DbTableInfo>
     */
    public function listTables(): array
    {
        $tables = array_values(array_filter($this->allTables(), static function (DbTableInfo $table): bool {
            foreach (self::EXCLUDE_TABLES as $pattern) {
                if (self::tableNameMatches($pattern, $table->name)) {
                    return false;
                }
            }

            return true;
        }));

        return self::sortByName($tables);
    }

    /**
     * DatabaseTableServiceImpl#getTable：按名匹配（忽略大小写相等或正则全匹配）后排序取第一张，没有时为 null。
     * Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）。
     */
    public function getTable(string $name): ?DbTableInfo
    {
        $matched = array_values(array_filter(
            $this->allTables(),
            static fn(DbTableInfo $table): bool => self::tableNameMatches($name, $table->name),
        ));
        if ($matched === []) {
            return null;
        }
        $table = self::sortByName($matched)[0];
        $fields = [];
        $positions = [];
        foreach ($this->mysqlFields($table->name) as $field) {
            $key = mb_strtolower($field->name, 'UTF-8');
            if (isset($positions[$key])) {
                $fields[$positions[$key]] = $field;
                continue;
            }
            $positions[$key] = count($fields);
            $fields[] = $field;
        }
        $havePrimaryKey = false;
        foreach ($fields as $field) {
            $havePrimaryKey = $havePrimaryKey || $field->keyFlag;
        }

        return new DbTableInfo($table->name, $table->comment, $havePrimaryKey, array_values($fields));
    }

    /**
     * 当前库的全部普通表，不排除任何表。
     *
     * @return list<DbTableInfo>
     */
    private function allTables(): array
    {
        $this->checkDriver();
        $rows = ($this->query)('SELECT CAST(TABLE_NAME AS CHAR) AS name, CAST(TABLE_COMMENT AS CHAR) AS comment '
            . "FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'", []);

        return array_map(static fn(array $row): DbTableInfo => new DbTableInfo(
            (string) $row['name'],
            self::formatComment($row['comment'] === null ? null : (string) $row['comment']),
        ), $rows);
    }

    /**
     * MySQL 表的字段，按列顺序。
     *
     * @return list<DbField>
     */
    private function mysqlFields(string $table): array
    {
        $keys = [];
        foreach (($this->query)('SELECT CAST(COLUMN_NAME AS CHAR) AS name FROM information_schema.KEY_COLUMN_USAGE '
            . "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND CONSTRAINT_NAME = 'PRIMARY'", [$table]) as $row) {
            $keys[(string) $row['name']] = true;
        }
        $rows = ($this->query)('SELECT CAST(COLUMN_NAME AS CHAR) AS name, CAST(DATA_TYPE AS CHAR) AS data_type, '
            . 'CAST(COLUMN_TYPE AS CHAR) AS column_type, CAST(IS_NULLABLE AS CHAR) AS nullable, '
            . 'CAST(COLUMN_COMMENT AS CHAR) AS comment, CAST(NUMERIC_PRECISION AS SIGNED) AS num_precision, '
            . 'CAST(NUMERIC_SCALE AS SIGNED) AS num_scale FROM information_schema.COLUMNS '
            . 'WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION', [$table]);
        $fields = [];
        foreach ($rows as $row) {
            $name = (string) $row['name'];
            $dataType = strtolower((string) $row['data_type']);
            $columnType = strtolower((string) $row['column_type']);
            $jdbcType = self::mysqlJdbcType($dataType, $columnType);
            $length = (int) ($row['num_precision'] ?? 0);
            if ($jdbcType === 'BIT' && $dataType === 'tinyint') {
                $length = 1;
            }
            $fields[] = new DbField(
                $name,
                $jdbcType,
                self::javaTypeOf($jdbcType, $length, (int) ($row['num_scale'] ?? 0)),
                CodegenNaming::underlineToCamel($name),
                (string) $row['nullable'] === 'YES',
                isset($keys[$name]),
                self::formatComment($row['comment'] === null ? null : (string) $row['comment']),
            );
        }

        return $fields;
    }

    private function checkDriver(): void
    {
        if ($this->driver !== 'mysql') {
            throw new \RuntimeException('代码生成暂只支持读取 MySQL 数据源的表结构（当前为 ' . $this->driver . '）');
        }
    }

    /**
     * DatabaseMetaDataWrapper#formatComment：空白注释为空串，`\r\n` 换成制表符。
     */
    public static function formatComment(?string $comment): string
    {
        if ($comment === null || preg_match('/^\s*$/u', $comment) === 1) {
            return '';
        }

        return str_replace("\r\n", "\t", $comment);
    }

    /**
     * StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当 Java 正则全匹配；PCRE 不认的写法按不匹配处理。
     */
    public static function tableNameMatches(string $pattern, string $table): bool
    {
        if (CodegenNaming::equalsIgnoreCase($pattern, $table)) {
            return true;
        }
        $result = @preg_match("\x01^(?:" . $pattern . ")\\z\x01u", $table);

        return $result === 1;
    }

    /**
     * Java Comparator.comparing(TableInfo::getName)：按 String#compareTo 稳定排序。
     *
     * @param list<DbTableInfo> $tables
     * @return list<DbTableInfo>
     */
    public static function sortByName(array $tables): array
    {
        usort($tables, static fn(DbTableInfo $a, DbTableInfo $b): int => CodegenNaming::javaCompare($a->name, $b->name));

        return $tables;
    }

    /**
     * MySQL 列的 JDBC 类型名（Connector/J MysqlType 对应的 java.sql.Types）。
     */
    public static function mysqlJdbcType(string $dataType, string $columnType): string
    {
        return match ($dataType) {
            'bit' => 'BIT',
            'tinyint' => str_starts_with($columnType, 'tinyint(1)') ? 'BIT' : 'TINYINT',
            'smallint' => 'SMALLINT',
            'mediumint', 'int', 'integer' => 'INTEGER',
            'bigint' => 'BIGINT',
            'float' => 'REAL',
            'double', 'real' => 'DOUBLE',
            'decimal', 'numeric' => 'DECIMAL',
            'date', 'year' => 'DATE',
            'datetime', 'timestamp' => 'TIMESTAMP',
            'time' => 'TIME',
            'char', 'enum', 'set' => 'CHAR',
            'varchar', 'tinytext' => 'VARCHAR',
            'text', 'mediumtext', 'longtext', 'json' => 'LONGVARCHAR',
            'binary' => 'BINARY',
            'varbinary', 'tinyblob' => 'VARBINARY',
            'blob', 'mediumblob', 'longblob' => 'LONGVARBINARY',
            'geometry', 'point', 'linestring', 'polygon', 'multipoint', 'multilinestring', 'multipolygon',
            'geometrycollection', 'geomcollection' => 'BINARY',
            default => 'OTHER',
        };
    }

    /**
     * Generator TypeRegistry#getColumnType（DateType.TIME_PACK）。
     */
    public static function javaTypeOf(string $jdbcType, int $length, int $scale): string
    {
        return match ($jdbcType) {
            'BIT' => $length > 1 ? 'byte[]' : 'Boolean',
            'BOOLEAN' => 'Boolean',
            'TINYINT' => 'Byte',
            'SMALLINT' => 'Short',
            'INTEGER' => 'Integer',
            'BIGINT' => 'Long',
            'FLOAT', 'REAL', 'DOUBLE' => 'Double',
            'DECIMAL', 'NUMERIC' => match (true) {
                $scale > 0 || $length > 18 => 'BigDecimal',
                $length > 9 => 'Long',
                $length > 4 => 'Integer',
                default => 'Short',
            },
            'DATE' => 'LocalDate',
            'TIME' => 'LocalTime',
            'TIMESTAMP' => 'LocalDateTime',
            'CHAR', 'VARCHAR', 'LONGVARCHAR', 'NCHAR', 'NVARCHAR', 'LONGNVARCHAR', 'CLOB', 'NCLOB' => 'String',
            'BINARY', 'VARBINARY', 'LONGVARBINARY', 'BLOB' => 'byte[]',
            default => 'Object',
        };
    }

    /**
     * yudao JdbcUtils#getDbType（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL），结果是
     * DbType 枚举名。
     */
    public static function dbTypeOfUrl(string $url): string
    {
        $url = strtolower(trim($url));
        $has = static fn(string $needle): bool => str_contains($url, $needle);
        $dbType = match (true) {
            $has(':mysql:') || $has(':cobar:') => 'MYSQL',
            $has(':mariadb:') => 'MARIADB',
            $has(':oracle:') => 'ORACLE',
            $has(':polardb:') || $has(':polardb2:') => 'POLARDB',
            $has(':sqlserver:') || $has(':microsoft:') => $has(':jtds') ? 'SQL_SERVER2005' : 'SQL_SERVER',
            $has(':postgresql:') => 'POSTGRE_SQL',
            $has(':hsqldb:') => 'HSQL',
            $has(':db2:') => 'DB2',
            $has(':sqlite:') => 'SQLITE',
            $has(':h2:') => 'H2',
            $has(':lealone:') => 'LEALONE',
            preg_match('/:dm\d*:/', $url) === 1 => 'DM',
            $has(':xugu:') => 'XU_GU',
            preg_match('/:kingbase\d*:/', $url) === 1 => 'KINGBASE_ES',
            $has(':phoenix:') => 'PHOENIX',
            $has(':zenith:') => 'GAUSS',
            $has(':gaussdb:') => 'GAUSS_DB',
            $has(':gbase:') => 'GBASE',
            $has(':gbasedbt-sqli:') || $has(':informix-sqli:') => 'GBASE_8S',
            $has(':gbase8s-pg:') => 'GBASE8S_PG',
            $has(':gbase8c:') => 'GBASE_8C',
            $has(':ch:') || $has(':clickhouse:') => 'CLICK_HOUSE',
            $has(':oscar:') => 'OSCAR',
            $has(':sybase:') => 'SYBASE',
            $has(':oceanbase:') => 'OCEAN_BASE',
            $has(':highgo:') => 'HIGH_GO',
            $has(':cubrid:') => 'CUBRID',
            $has(':sundb:') => 'SUNDB',
            $has(':sap:') => 'SAP_HANA',
            $has(':impala:') => 'IMPALA',
            $has(':vertica:') => 'VERTICA',
            $has(':xcloud:') => 'XCloud',
            $has(':firebirdsql:') => 'FIREBIRD',
            $has(':redshift:') => 'REDSHIFT',
            $has(':opengauss:') => 'OPENGAUSS',
            $has(':taos:') || $has(':taos-rs:') || $has(':taos-ws:') => 'TDENGINE',
            $has(':informix') => 'INFORMIX',
            $has(':sinodb') => 'SINODB',
            $has(':uxdb:') => 'UXDB',
            $has(':trino:') => 'TRINO',
            $has(':presto:') => 'PRESTO',
            $has(':derby:') => 'DERBY',
            $has(':vastbase:') => 'VASTBASE',
            $has(':goldendb:') => 'GOLDENDB',
            $has(':duckdb:') => 'DUCKDB',
            $has(':yasdb:') => 'YASDB',
            $has(':hive2:') || $has(':inceptor2:') => 'HIVE2',
            default => 'OTHER',
        };

        return in_array($dbType, ['HIGH_GO', 'OPENGAUSS', 'GAUSS_DB'], true) ? 'POSTGRE_SQL' : $dbType;
    }
}
