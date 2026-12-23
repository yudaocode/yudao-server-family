<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen\meta;

use app\infra\codegen\CodegenBuilder;
use app\infra\codegen\meta\CodegenNaming;
use app\infra\codegen\meta\DatabaseTableReader;
use app\infra\codegen\meta\DbField;
use app\infra\codegen\meta\DbTableInfo;
use PHPUnit\Framework\TestCase;

/**
 * 命名、类型换算、表名匹配与默认值（期望值来自 hutool 5.8.48、MyBatis Plus 3.5.18.1 的实际结果；用例同 Go
 * `naming_test.go`）。
 */
final class CodegenNamingTest extends TestCase
{
    public function testHutoolNaming(): void
    {
        $cases = [
            [CodegenNaming::toUnderlineCase('DictType'), 'dict_type'],
            [CodegenNaming::toUnderlineCase('Demo01Contact'), 'demo01_contact'],
            [CodegenNaming::toUnderlineCase('ABCDef'), 'ABC_def'],
            [CodegenNaming::toUnderlineCase('ABC'), 'ABC'],
            [CodegenNaming::toSymbolCase('aBC', '-'), 'a-BC'],
            [CodegenNaming::toSymbolCase('Demo03Student', '-'), 'demo03-student'],
            [CodegenNaming::toSymbolCase('studentId', '-'), 'student-id'],
            [CodegenNaming::toCamelCase('dict_type'), 'dictType'],
            [CodegenNaming::toCamelCase('demo01_contact'), 'demo01Contact'],
            [CodegenNaming::toCamelCase('Abc'), 'Abc'],
            [CodegenNaming::toCamelCase('ab__CD_'), 'abCd'],
            [CodegenNaming::subBefore('system_dict_type', '_'), 'system'],
            [CodegenNaming::subBefore('dict', '_'), 'dict'],
            [CodegenNaming::subBefore('_dict', '_'), ''],
            [CodegenNaming::subAfter('system_dict_type', '_'), 'dict_type'],
            [CodegenNaming::subAfter('dict', '_'), ''],
            [CodegenNaming::removeSuffixIgnoreCase('示例联系人表', '表'), '示例联系人'],
            [CodegenNaming::removeSuffixIgnoreCase('Users TABLE', 'table'), 'Users '],
            [CodegenNaming::removePrefix('SystemDept', 'System'), 'Dept'],
            [CodegenNaming::removePrefix('Dept', 'system'), 'Dept'],
            [CodegenNaming::sanitizeComment('a"b\'c'), 'a“b‘c'],
            [CodegenNaming::removeLineContains("a\nxb\nc\n\n", 'x'), "a\nc"],
            [CodegenNaming::removeLineContains("\nx\nb", 'x'), "\nb"],
            [CodegenNaming::underlineToCamel('create_time'), 'createTime'],
            [CodegenNaming::underlineToCamel('USER_ID'), 'userId'],
            [CodegenNaming::underlineToCamel('userName'), 'userName'],
            [CodegenNaming::underlineToCamel('Id'), 'id'],
            [CodegenNaming::underlineToCamel('_a__b_'), 'aB'],
            [CodegenNaming::underlineToCamel('c_int_unsigned'), 'cIntUnsigned'],
            [CodegenNaming::underlineToCamel('Mixed_Case'), 'mixedCase'],
            [CodegenNaming::upperFirst('ß'), 'ß'],
            [CodegenNaming::lowerFirst('Éa'), 'éa'],
        ];
        foreach ($cases as $index => [$got, $want]) {
            self::assertSame($want, $got, 'case ' . $index);
        }
    }

    public function testTypes(): void
    {
        foreach ([['DECIMAL', 10, 2, 'BigDecimal'], ['DECIMAL', 10, 0, 'Long'], ['DECIMAL', 5, 0, 'Integer'],
            ['DECIMAL', 4, 0, 'Short'], ['DECIMAL', 19, 0, 'BigDecimal'], ['BIT', 8, 0, 'byte[]'], ['BIT', 1, 0, 'Boolean'],
            ['OTHER', 0, 0, 'Object'], ['TIMESTAMP', 0, 0, 'LocalDateTime'], ['LONGVARCHAR', 0, 0, 'String']] as [$jdbc, $length, $scale, $want]) {
            self::assertSame($want, DatabaseTableReader::javaTypeOf($jdbc, $length, $scale), $jdbc . $length . $scale);
        }
        self::assertSame('BIT', DatabaseTableReader::mysqlJdbcType('tinyint', 'tinyint(1)'));
        self::assertSame('TINYINT', DatabaseTableReader::mysqlJdbcType('tinyint', 'tinyint'));
        foreach (['  ' => '', "a\r\nb" => "a\tb", '　' => ''] as $raw => $want) {
            self::assertSame($want, DatabaseTableReader::formatComment((string) $raw));
        }
        self::assertSame('', DatabaseTableReader::formatComment(null));
    }

    /**
     * 期望值来自 MyBatis Plus 3.5.18.1 JdbcUtils#getDbType 的实际运行结果（加上 yudao 的归类）。
     */
    public function testDbTypeOfUrl(): void
    {
        foreach ([
            'jdbc:mysql://h/db' => 'MYSQL', 'JDBC:MYSQL://H/DB' => 'MYSQL', 'jdbc:mariadb://h' => 'MARIADB',
            'jdbc:oracle:thin:@h' => 'ORACLE', 'jdbc:sqlserver2012://h' => 'OTHER', 'jdbc:sqlserver://h' => 'SQL_SERVER',
            'jdbc:jtds:sqlserver://h' => 'SQL_SERVER2005', 'jdbc:postgresql://h/db' => 'POSTGRE_SQL', 'jdbc:dm8://h' => 'DM',
            'jdbc:kingbase8://h' => 'KINGBASE_ES', 'jdbc:oscar://h' => 'OSCAR', 'jdbc:oceanbase://h' => 'OCEAN_BASE',
            'jdbc:h2:mem:x' => 'H2', 'jdbc:highgo://h' => 'POSTGRE_SQL', 'jdbc:opengauss://h' => 'POSTGRE_SQL',
            'jdbc:gaussdb://h' => 'POSTGRE_SQL', 'jdbc:greenplum://h' => 'OTHER',
        ] as $url => $want) {
            self::assertSame($want, DatabaseTableReader::dbTypeOfUrl($url), $url);
        }
    }

    public function testTableNameMatches(): void
    {
        [$workflow, $hs, $dollar] = DatabaseTableReader::EXCLUDE_TABLES;
        foreach ([[$workflow, 'act_x', true], [$workflow, 'QRTZ_X', true], [$workflow, 'act_', false], [$hs, 'hs_x', true],
            [$dollar, 'a$b', true], [$dollar, 'a$', true], [$dollar, '$a', false], ['probe_types', 'PROBE_TYPES', true],
            ['probe.types', 'probe_types', true], ['probe', 'probe_types', false], ["\x01", 'probe_types', false],
            ['(', '(', true], ['(\w+)+[!?]', str_repeat('a', 64), false]] as [$pattern, $table, $want]) {
            self::assertSame($want, DatabaseTableReader::tableNameMatches($pattern, $table), $pattern . ' ' . $table);
        }
        // 与 mybatis-plus-generator 3.5.18.1 实跑一致：Pattern#matches 抛 PatternSyntaxException
        foreach (['[', '*', '(', '\\', '(?<n', 'a)|(.*'] as $pattern) {
            try {
                DatabaseTableReader::tableNameMatches($pattern, 'probe_types');
                self::fail($pattern);
            } catch (\RuntimeException $e) {
                self::assertSame('表名不是合法的正则：' . $pattern, $e->getMessage());
            }
        }
        $sorted = DatabaseTableReader::sortByName([new DbTableInfo('b', ''), new DbTableInfo('B', ''), new DbTableInfo('a_b', ''), new DbTableInfo('a', '')]);
        self::assertSame(['B', 'a', 'a_b', 'b'], array_map(static fn(DbTableInfo $table): string => $table->name, $sorted));
    }

    public function testListAndGetTable(): void
    {
        $queries = [];
        $reader = new DatabaseTableReader(static function (string $sql, array $binds) use (&$queries): array {
            $queries[] = $binds;
            if (str_contains($sql, 'information_schema.TABLES')) {
                return [['name' => 'b_t', 'comment' => 'B'], ['name' => 'act_x', 'comment' => 'x'], ['name' => 'A_t', 'comment' => "a\r\nb"]];
            }
            if (str_contains($sql, 'KEY_COLUMN_USAGE')) {
                return [['name' => 'id']];
            }

            return [
                ['name' => 'id', 'data_type' => 'BIGINT', 'column_type' => 'bigint', 'nullable' => 'NO', 'comment' => '编号', 'num_precision' => 19, 'num_scale' => 0],
                ['name' => 'ok', 'data_type' => 'tinyint', 'column_type' => 'tinyint(1)', 'nullable' => 'YES', 'comment' => ' ', 'num_precision' => 3, 'num_scale' => 0],
                ['name' => 'OK', 'data_type' => 'int', 'column_type' => 'int', 'nullable' => 'YES', 'comment' => '覆盖', 'num_precision' => 10, 'num_scale' => 0],
            ];
        }, 'mysql');
        self::assertSame(['A_t', 'b_t'], array_map(static fn(DbTableInfo $table): string => $table->name, $reader->listTables()));
        $table = $reader->getTable('a_T');
        self::assertNotNull($table);
        self::assertSame(['A_t', "a\tb", true], [$table->name, $table->comment, $table->havePrimaryKey]);
        // 忽略大小写重名的列：后一列覆盖前一列，位置不变
        self::assertSame([['id', 'Long', true], ['OK', 'Integer', false]], array_map(
            static fn(DbField $field): array => [$field->name, $field->javaType, $field->keyFlag],
            $table->fields,
        ));
        self::assertNull($reader->getTable('none'));
        $this->expectException(\RuntimeException::class);
        (new DatabaseTableReader(static fn(string $sql, array $binds): array => [], 'oci'))->listTables();
    }

    /** 导入的表名：null、空串同列表取第一张，逗号拆分，只有逗号时不过滤（系统表也在内）。 */
    public function testGetTableNames(): void
    {
        $reader = new DatabaseTableReader(static fn(string $sql, array $binds): array => str_contains($sql, 'information_schema.TABLES')
            ? [['name' => 'b_t', 'comment' => 'B'], ['name' => 'act_x', 'comment' => 'x'], ['name' => 'c_t', 'comment' => 'C']]
            : [], 'mysql');
        foreach ([['', 'b_t'], [',', 'act_x'], [',,', 'act_x'], ['c_t,b_t', 'b_t'], [',c_t', 'c_t'], ['c_t,', 'c_t'], ['none,', null], [null, 'b_t']] as [$name, $want]) {
            self::assertSame($want, $reader->getTable($name)?->name, json_encode($name, JSON_THROW_ON_ERROR));
        }
    }

    public function testBuilder(): void
    {
        $table = CodegenBuilder::buildTable(new DbTableInfo('yudao_demo01_contact', '示例"联系人"表'));
        self::assertSame(['yudao', 'demo01contact', 'Demo01Contact', '示例“联系人“', '示例"联系人"表', 1], [
            $table['module_name'], $table['business_name'], $table['class_name'], $table['class_comment'], $table['table_comment'],
            $table['template_type'],
        ]);
        $table = CodegenBuilder::buildTable(new DbTableInfo('single', ''));
        self::assertSame(['single', '', ''], [$table['module_name'], $table['business_name'], $table['class_name']]);
        $field = static fn(string $name, string $property, string $javaType, bool $key): DbField => new DbField($name, 'VARCHAR', $javaType, $property, true, $key, '说明"引号\'');
        $columns = CodegenBuilder::buildColumns(7, [
            $field('id', 'id', 'Long', true), $field('user_name', 'userName', 'String', false),
            $field('status', 'status', 'Byte', false), $field('create_time', 'createTime', 'LocalDateTime', false),
            $field('updater', 'updater', 'String', false), $field('is_ok', 'isOk', 'Boolean', false),
            $field('avatar_url', 'avatarUrl', 'String', false), $field('birth_date', 'birthDate', 'LocalDate', false),
        ]);
        $ops = static fn(int $i): array => [$columns[$i]['create_operation'], $columns[$i]['update_operation'], $columns[$i]['list_operation'], $columns[$i]['list_operation_result']];
        self::assertSame([1, [false, true, false, true], 'input', 7, '说明“引号‘'], [$columns[0]['ordinal_position'], $ops(0), $columns[0]['html_type'], $columns[0]['table_id'], $columns[0]['column_comment']]);
        $example = (int) $columns[0]['example'];
        self::assertTrue($example >= 1 && $example < 32767);
        self::assertSame([[true, true, true, true], 'LIKE'], [$ops(1), $columns[1]['list_operation_condition']]);
        self::assertContains($columns[1]['example'], ['张三', '李四', '王五', '赵六', '芋艿']);
        self::assertSame(['Integer', 'radio'], [$columns[2]['java_type'], $columns[2]['html_type']]);
        self::assertSame([[false, false, true, true], 'BETWEEN', 'datetime'], [$ops(3), $columns[3]['list_operation_condition'], $columns[3]['html_type']]);
        self::assertSame([false, false, false, false], $ops(4));
        self::assertSame(['radio', null], [$columns[5]['html_type'], $columns[5]['example']]);
        self::assertSame(['input', 'https://www.iocoder.cn'], [$columns[6]['html_type'], $columns[6]['example']]);
        self::assertSame(['datetime', 'BETWEEN'], [$columns[7]['html_type'], $columns[7]['list_operation_condition']]);
    }
}
