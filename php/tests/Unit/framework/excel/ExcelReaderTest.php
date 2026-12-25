<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\ExcelException;
use app\framework\excel\ExcelReader;
use app\framework\excel\Row;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class ExcelReaderTest extends TestCase
{
    /**
     * 固定 Java 9be291b8 的 ExcelUtils#read 实跑样本（JDK 17.0.17、Fesod 2.1.0-incubating、commons-csv 1.14.1，默认字符集
     * UTF-8），从 7.5 万条里分层抽取。每行为内容的十六进制、制表符、结果；结果为 error，或 ok 加每行数据的 a、b（String，
     * `x` 加 UTF-8 十六进制）和 n（Long）三列，null 为 `-`。
     */
    private const string JAVA_SAMPLES = __DIR__ . '/../../../fixtures/framework/excel/csv-java.txt';

    public function testCsvMatchesJavaSamples(): void
    {
        $lines = file(self::JAVA_SAMPLES, FILE_IGNORE_NEW_LINES);
        self::assertIsArray($lines);
        self::assertCount(370, $lines);
        $actual = [];
        foreach ($lines as $line) {
            $hex = explode("\t", $line)[0];
            $actual[] = $hex . "\t" . self::javaFormat((string) hex2bin($hex));
        }

        self::assertSame($lines, $actual);
    }

    private static function javaFormat(string $content): string
    {
        $cell = static fn(?string $value): string => $value === null ? '-' : 'x' . bin2hex($value);
        try {
            $text = 'ok';
            foreach (ExcelReader::read($content) as $row) {
                $text .= ' ' . $cell($row->string('a')) . ',' . $cell($row->string('b')) . ',' . ($row->long('n') ?? '-');
            }

            return $text;
        } catch (ExcelException) {
            return 'error';
        }
    }

    /**
     * @param list<list<string|null>> $expected
     */
    #[DataProvider('csvCases')]
    public function testCsv(string $content, array $expected): void
    {
        self::assertSame($expected, array_map(
            static fn(Row $row): array => [$row->string('a'), $row->string('b')],
            ExcelReader::read($content),
        ));
    }

    /**
     * @return iterable<string, array{string, list<list<string|null>>}>
     */
    public static function csvCases(): iterable
    {
        yield '空文件' => ['', []];
        yield '只有表头' => ["a,b\n", []];
        yield 'BOM 与表头空白' => ["\u{FEFF} a , b \n1,2", [['1', '2']]];
        yield '同名表头取第一列' => ["a,a,b\n1,2,3", [['1', '3']]];
        yield '引号内的逗号、双引号与换行' => ["a,b\r\n\"x,\"\"y\"\"\",\"1\r\n2\"\r\n", [['x,"y"', "1\r\n2"]]];
        yield '引号后的空白' => ["a,b\n\"x\" ,y", [['x', 'y']]];
        yield '字段中间的引号' => ["a,b\nx\"y,z", [['x"y', 'z']]];
        yield '没有配对的引号丢弃该条' => ["a,b\n1,2\n3,\"4\n5,6", [['1', '2']]];
        yield '空行跳过、空单元格的行保留' => ["a,b\n\n\r\n,\n \n", [[null, null], [null, null]]];
        yield '只剩控制字符时为空串' => ["a,b\n\0,\u{3000}", [['', null]]];
        yield '非法 UTF-8' => ["a,b\n\xE4\xB8,\xED\xA0\x80", [["\u{FFFD}", "\u{FFFD}"]]];
        // 不足 xlsx、xls 文件头的内容按 CSV 读
        yield 'PK 开头' => ["PK,a\n1,2", [['2', null]]];
        yield 'xls 文件头不完整' => ["\xD0\xCF\x11\xE0,a\n1,2", [['2', null]]];
    }

    public function testReadsXlsxByContent(): void
    {
        $text = static fn(string $ref, string $value): string => '<c r="' . $ref . '" t="inlineStr"><is><t>' . $value . '</t></is></c>';
        $rows = ExcelReader::read(XlsxFixture::build([], '<row r="1">' . $text('A1', 'a') . '</row><row r="2">' . $text('A2', 'x,y') . '</row>'));

        self::assertCount(1, $rows);
        self::assertSame('x,y', $rows[0]->string('a'));
    }

    #[DataProvider('invalidFiles')]
    public function testInvalidFiles(string $content, string $message): void
    {
        $this->expectException(ExcelException::class);
        $this->expectExceptionMessage($message);
        ExcelReader::read($content);
    }

    /**
     * @return iterable<string, array{string, string}>
     */
    public static function invalidFiles(): iterable
    {
        yield 'xls' => ["\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1 xls", '不支持 xls（BIFF）格式'];
        yield '损坏的 xlsx' => ["PK\x03\x04 not a zip", 'Excel 文件不是合法的 xlsx'];
        yield 'CSV 引号后有多余字符' => ["a,b\n\"x\"y,z", '双引号之后有多余字符'];
    }
}
