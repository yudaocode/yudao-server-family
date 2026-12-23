<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen\meta;

use app\infra\codegen\meta\DatabaseTableReader;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * PostgreSQL 列的 JDBC 类型与长度：期望值来自 pgjdbc 42.7.14 getColumns 的实际结果（与 Go TestPostgresJDBCType、
 * TestPostgresLength 及 Rust infra::codegen::meta 的同名用例一致）。
 */
final class DatabaseTableReaderTest extends TestCase
{
    /**
     * @return list<array{string, string, string, string}>
     */
    public static function postgresTypes(): array
    {
        return [
            ['int8', 'b', 'N', 'BIGINT'],
            ['oid', 'b', 'N', 'BIGINT'],
            ['bool', 'b', 'B', 'BIT'],
            ['text', 'b', 'S', 'VARCHAR'],
            ['timestamptz', 'b', 'D', 'TIMESTAMP'],
            ['timetz', 'b', 'D', 'TIME'],
            ['bytea', 'b', 'U', 'BINARY'],
            ['money', 'b', 'N', 'DOUBLE'],
            ['xml', 'b', 'U', 'SQLXML'],
            ['jsonb', 'b', 'U', 'OTHER'],
            ['varbit', 'b', 'V', 'OTHER'],
            ['_int4', 'b', 'A', 'ARRAY'],
            ['mood', 'e', 'E', 'VARCHAR'],
            ['my_domain', 'd', 'S', 'DISTINCT'],
            ['my_row', 'c', 'C', 'STRUCT'],
            ['char', 'b', 'Z', 'CHAR'],
            ['refcursor', 'b', 'U', 'OTHER'],
            ['point', 'b', 'G', 'OTHER'],
        ];
    }

    #[DataProvider('postgresTypes')]
    public function testPostgresJdbcType(string $typeName, string $typtype, string $category, string $expected): void
    {
        self::assertSame($expected, DatabaseTableReader::postgresJdbcType($typeName, $typtype, $category));
    }

    /**
     * SQL Server：JDBC 类型同 mssql-jdbc，Java 类型同 Generator 的 SqlServerTypeConvert（与 .NET CodegenMeta 的用例一致）。
     */
    public function testSqlServerTypes(): void
    {
        foreach ([
            ['bigint', 'BIGINT', 'Long'], ['smallint', 'SMALLINT', 'Integer'], ['tinyint', 'TINYINT', 'Integer'], ['bit', 'BIT', 'Boolean'],
            ['nvarchar', 'NVARCHAR', 'String'], ['ntext', 'LONGNVARCHAR', 'String'], ['uniqueidentifier', 'CHAR', 'String'],
            ['datetime2', 'TIMESTAMP', 'LocalDateTime'], ['date', 'DATE', 'LocalDate'], ['time', 'TIME', 'LocalTime'], ['timestamp', 'BINARY', 'byte[]'],
            ['numeric', 'NUMERIC', 'BigDecimal'], ['money', 'DECIMAL', 'BigDecimal'], ['real', 'REAL', 'Float'], ['float', 'DOUBLE', 'Double'],
            ['varbinary', 'VARBINARY', 'byte[]'], ['geometry', 'OTHER', 'String'],
        ] as [$typeName, $jdbcType, $javaType]) {
            self::assertSame([$jdbcType, $javaType], [DatabaseTableReader::sqlServerJdbcType($typeName), DatabaseTableReader::sqlServerJavaType($typeName)], $typeName);
        }
    }

    public function testPostgresLength(): void
    {
        self::assertSame([1, 0], DatabaseTableReader::postgresLength('bool', -1));
        self::assertSame([8, 0], DatabaseTableReader::postgresLength('bit', 8));
        self::assertSame([10, 2], DatabaseTableReader::postgresLength('numeric', (10 << 16 | 2) + 4), 'numeric(10,2)');
        self::assertSame([0, 0], DatabaseTableReader::postgresLength('numeric', -1));
        self::assertSame([0, 0], DatabaseTableReader::postgresLength('int4', -1));
        self::assertSame('Short', DatabaseTableReader::javaTypeOf('NUMERIC', 0, 0), '不带精度的 numeric');
        self::assertSame('Object', DatabaseTableReader::javaTypeOf('DISTINCT', 20, 0), '域');
    }
}
