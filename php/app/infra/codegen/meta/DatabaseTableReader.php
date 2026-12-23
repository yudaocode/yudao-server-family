<?php

declare(strict_types=1);

namespace app\infra\codegen\meta;

/**
 * 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData；
 * 同 Go `infra/codegen/meta.go`）。
 *
 * MySQL 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
 * tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）
 * 换算；对照是 Java 读取同一批 MySQL 8.4 表的实测（e2e/go/fixtures/codegen_mysql_meta.json）。PostgreSQL 经 pg_catalog
 * 读取当前 schema（current_schema()）的普通表与分区表，JDBC 类型名按 pgjdbc 42.7 `getColumns`（同 Go
 * `postgresJDBCType`，期望值来自 Rust 侧 Java 读取同一批 PostgreSQL 17 表的实测，e2e/go 的代码生成用例逐项比对）。
 * SQL Server 的 Java 类型改按类型名换算（Generator 在 SQL Server 上用 SQLQuery 与 SqlServerTypeConvert），同 .NET
 * `CodegenMeta`。其它数据库按系统异常。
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
     * @param string $driver PDO 驱动名（mysql、pgsql、sqlsrv）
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
     * 名字为 null 或空串时同列表，取排除系统表后的第一张；StrategyConfig#addInclude 按逗号拆开，拆完没有名字（如 `,`）
     * 时不过滤。Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）。
     */
    public function getTable(?string $name): ?DbTableInfo
    {
        if ($name === null || $name === '') {
            $matched = $this->listTables();
        } else {
            // Java split 去掉末尾的空串，中间的空串匹配不到表
            $names = array_filter(explode(',', $name), static fn(string $part): bool => $part !== '');
            $matched = self::sortByName(array_values(array_filter(
                $this->allTables(),
                static fn(DbTableInfo $table): bool => $names === []
                    || array_any($names, static fn(string $part): bool => self::tableNameMatches($part, $table->name)),
            )));
        }
        if ($matched === []) {
            return null;
        }
        $table = $matched[0];
        $fields = [];
        $positions = [];
        $columns = match ($this->driver) {
            'pgsql' => $this->postgresFields($table->name),
            'sqlsrv' => $this->sqlServerFields($table->name),
            default => $this->mysqlFields($table->name),
        };
        foreach ($columns as $field) {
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
     * 当前库的全部普通表，不排除任何表。SQL Server 照 Generator 的 SqlServerQuery 连视图一起读，再去掉注释含 VIEW 的
     * （SQLQuery 的 skipView 只看注释）。
     *
     * @return list<DbTableInfo>
     */
    private function allTables(): array
    {
        $this->checkDriver();
        $rows = ($this->query)(match ($this->driver) {
            'pgsql' => "SELECT CAST(c.relname AS TEXT) AS name, obj_description(c.oid, 'pg_class') AS comment "
                . 'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace '
                . "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')",
            'sqlsrv' => 'SELECT CAST(so.name AS nvarchar(500)) AS name, CAST(sep.value AS nvarchar(500)) AS comment FROM sysobjects so '
                . "LEFT JOIN sys.extended_properties sep ON sep.major_id = so.id AND sep.minor_id = 0 WHERE so.xtype = 'U' OR so.xtype = 'V'",
            default => 'SELECT CAST(TABLE_NAME AS CHAR) AS name, CAST(TABLE_COMMENT AS CHAR) AS comment '
                . "FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'",
        }, []);
        $tables = array_map(static fn(array $row): DbTableInfo => new DbTableInfo(
            (string) $row['name'],
            self::formatComment($row['comment'] === null ? null : (string) $row['comment']),
        ), $rows);

        return $this->driver !== 'sqlsrv' ? $tables
            : array_values(array_filter($tables, static fn(DbTableInfo $table): bool => stripos($table->comment, 'VIEW') === false));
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

    /**
     * PostgreSQL 表（当前 schema）的字段，按列顺序；跳过已删除的列。非空包括域上的 NOT NULL（同 pgjdbc）。
     *
     * @return list<DbField>
     */
    private function postgresFields(string $table): array
    {
        $rows = ($this->query)('SELECT CAST(a.attname AS TEXT) AS name, CAST(t.typname AS TEXT) AS type_name, '
            . 'CAST(t.typtype AS TEXT) AS typtype, CAST(t.typcategory AS TEXT) AS category, a.atttypmod AS typmod, '
            . "(a.attnotnull OR (t.typtype = 'd' AND t.typnotnull)) AS not_null, col_description(c.oid, a.attnum) AS comment, "
            . 'EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indrelid = c.oid AND i.indisprimary AND a.attnum = ANY (i.indkey)) AS key_flag '
            . 'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace '
            . 'JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid JOIN pg_catalog.pg_type t ON t.oid = a.atttypid '
            . 'WHERE n.nspname = current_schema() AND c.relname = ? AND a.attnum > 0 AND NOT a.attisdropped '
            . 'ORDER BY a.attnum', [$table]);
        $fields = [];
        foreach ($rows as $row) {
            $name = (string) $row['name'];
            $typeName = (string) $row['type_name'];
            $jdbcType = self::postgresJdbcType($typeName, (string) $row['typtype'], (string) $row['category']);
            [$length, $scale] = self::postgresLength($typeName, (int) $row['typmod']);
            $fields[] = new DbField(
                $name,
                $jdbcType,
                self::javaTypeOf($jdbcType, $length, $scale),
                CodegenNaming::underlineToCamel($name),
                !self::truthy($row['not_null']),
                self::truthy($row['key_flag']),
                self::formatComment($row['comment'] === null ? null : (string) $row['comment']),
            );
        }

        return $fields;
    }

    /**
     * SQL Server 表的字段，按列顺序；注释取列的扩展属性（同 SqlServerQuery，不按属性名过滤）。
     *
     * @return list<DbField>
     */
    private function sqlServerFields(string $table): array
    {
        $rows = ($this->query)('SELECT b.name AS name, t.name AS type_name, CAST(b.is_nullable AS int) AS nullable, CAST(c.value AS nvarchar(500)) AS comment, '
            . 'CASE WHEN EXISTS (SELECT 1 FROM sys.indexes i JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id '
            . 'WHERE i.object_id = b.object_id AND i.is_primary_key = 1 AND k.column_id = b.column_id) THEN 1 ELSE 0 END AS key_flag '
            . 'FROM sys.objects a JOIN sys.columns b ON b.object_id = a.object_id JOIN sys.types t ON t.user_type_id = b.user_type_id '
            . 'LEFT JOIN sys.extended_properties c ON c.class = 1 AND c.major_id = b.object_id AND c.minor_id = b.column_id '
            . "WHERE a.type IN ('U', 'V') AND a.name = ? AND t.name <> 'sysname' ORDER BY b.column_id", [$table]);

        return array_map(static function (array $row): DbField {
            $name = (string) $row['name'];
            $typeName = strtolower((string) $row['type_name']);

            return new DbField(
                $name,
                self::sqlServerJdbcType($typeName),
                self::sqlServerJavaType($typeName),
                CodegenNaming::underlineToCamel($name),
                (int) $row['nullable'] === 1,
                (int) $row['key_flag'] === 1,
                self::formatComment($row['comment'] === null ? null : (string) $row['comment']),
            );
        }, $rows);
    }

    /** SQL Server 列的 JDBC 类型名（mssql-jdbc getColumns 的 DATA_TYPE）。 */
    public static function sqlServerJdbcType(string $typeName): string
    {
        return match ($typeName) {
            'bit' => 'BIT',
            'tinyint' => 'TINYINT',
            'smallint' => 'SMALLINT',
            'int' => 'INTEGER',
            'bigint' => 'BIGINT',
            'real' => 'REAL',
            'float' => 'DOUBLE',
            'decimal', 'money', 'smallmoney' => 'DECIMAL',
            'numeric' => 'NUMERIC',
            'date' => 'DATE',
            'time' => 'TIME',
            'datetime', 'datetime2', 'smalldatetime' => 'TIMESTAMP',
            'datetimeoffset' => 'DATETIMEOFFSET',
            'char', 'uniqueidentifier' => 'CHAR',
            'varchar' => 'VARCHAR',
            'text' => 'LONGVARCHAR',
            'nchar' => 'NCHAR',
            'nvarchar' => 'NVARCHAR',
            'ntext', 'xml' => 'LONGNVARCHAR',
            'binary', 'timestamp' => 'BINARY',
            'varbinary' => 'VARBINARY',
            'image' => 'LONGVARBINARY',
            default => 'OTHER',
        };
    }

    /** Generator SqlServerTypeConvert（DateType.TIME_PACK）：按类型名依次包含匹配，smallint、tinyint 都是 Integer。 */
    public static function sqlServerJavaType(string $typeName): string
    {
        $has = static fn(string ...$needles): bool => array_any($needles, static fn(string $needle): bool => str_contains($typeName, $needle));

        return match (true) {
            $has('char', 'xml', 'text') => 'String',
            $has('bigint') => 'Long',
            $has('int') => 'Integer',
            $has('timestamp') => 'byte[]',
            $typeName === 'date' => 'LocalDate',
            $typeName === 'time' => 'LocalTime',
            $has('date', 'time') => 'LocalDateTime',
            $has('bit') => 'Boolean',
            $has('decimal', 'numeric', 'money') => 'BigDecimal',
            $has('binary', 'image') => 'byte[]',
            $has('float') => 'Double',
            $has('real') => 'Float',
            default => 'String',
        };
    }

    /** PostgreSQL 布尔列：原生预处理读成 bool，模拟预处理时是 t / f。 */
    private static function truthy(mixed $value): bool
    {
        return $value === true || $value === 1 || $value === 't' || $value === '1';
    }

    private function checkDriver(): void
    {
        if (!in_array($this->driver, ['mysql', 'pgsql', 'sqlsrv'], true)) {
            throw new \RuntimeException('代码生成只支持读取 MySQL、PostgreSQL、SQL Server 数据源的表结构（当前为 ' . $this->driver . '）');
        }
    }

    /**
     * PostgreSQL 列的 JDBC 类型名（pgjdbc getColumns 的 DATA_TYPE）：域、复合、枚举按 typtype 判断，数组按 typcategory，
     * 其余按内置类型名（TypeInfoCache），未知类型为 OTHER（同 Go `postgresJDBCType`）。
     */
    public static function postgresJdbcType(string $typeName, string $typtype, string $category): string
    {
        return match (true) {
            $typtype === 'c' => 'STRUCT',
            $typtype === 'd' => 'DISTINCT',
            $typtype === 'e' => 'VARCHAR',
            $category === 'A' => 'ARRAY',
            default => match ($typeName) {
                'int2' => 'SMALLINT',
                'int4' => 'INTEGER',
                'int8', 'oid' => 'BIGINT',
                'money', 'float8' => 'DOUBLE',
                'numeric' => 'NUMERIC',
                'float4' => 'REAL',
                'char', 'bpchar' => 'CHAR',
                'varchar', 'text', 'name' => 'VARCHAR',
                'bytea' => 'BINARY',
                'bool', 'bit' => 'BIT',
                'date' => 'DATE',
                'time', 'timetz' => 'TIME',
                'timestamp', 'timestamptz' => 'TIMESTAMP',
                'xml' => 'SQLXML',
                default => 'OTHER',
            },
        };
    }

    /**
     * pgjdbc 报告的 COLUMN_SIZE、DECIMAL_DIGITS 中代码生成用到的部分：bool 长度 1，bit(n) 长度 n，numeric(p,s) 为 (p, s)，
     * 不带精度的 numeric 为 (0, 0)。其它类型的长度不影响 Java 类型，记为 0（同 Go `postgresLength`）。
     *
     * @return array{0: int, 1: int}
     */
    public static function postgresLength(string $typeName, int $typmod): array
    {
        if ($typeName === 'bool') {
            return [1, 0];
        }
        if ($typeName === 'bit') {
            return [max($typmod, 0), 0];
        }
        if ($typeName === 'numeric' && $typmod >= 4) {
            $typmod -= 4;

            return [($typmod >> 16) & 0xffff, $typmod & 0xffff];
        }

        return [0, 0];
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
     * StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当正则全匹配。编译不了的正则同 Java
     * Pattern#matches 抛异常；超过 pcre.backtrack_limit 的按不匹配处理，不会一直回溯。
     */
    public static function tableNameMatches(string $pattern, string $table): bool
    {
        if (CodegenNaming::equalsIgnoreCase($pattern, $table)) {
            return true;
        }
        // 定界符换成转义；先单独编译，`a)|(b` 这类括号不配对的写法套进分组后反而合法
        $pattern = str_replace("\x01", '\x01', $pattern);
        if (@preg_match("\x01" . $pattern . "\x01u", '') === false) {
            throw new \RuntimeException('表名不是合法的正则：' . $pattern);
        }

        return @preg_match("\x01^(?:" . $pattern . ")\\z\x01u", $table) === 1;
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
