<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\Cell;
use app\framework\excel\ExcelException;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\excel\XlsxReader;
use app\framework\excel\ZipReader;
use PHPUnit\Framework\TestCase;

final class SheetTest extends TestCase
{
    /**
     * @return array<string, string>
     */
    private static function unzip(string $content): array
    {
        return ZipReader::extract($content, static fn(string $name): bool => true);
    }

    public function testJavaLocalDateTimeFormats(): void
    {
        $utc = new \DateTimeZone('UTC');
        self::assertSame('2026-01-02T03:04', Sheet::javaLocalDateTime(new \DateTimeImmutable('2026-01-02 03:04:00', $utc)));
        self::assertSame('2026-01-02T03:04:05', Sheet::javaLocalDateTime(new \DateTimeImmutable('2026-01-02 03:04:05', $utc)));
        self::assertSame('2026-01-02T03:04:00.120', Sheet::javaLocalDateTime(new \DateTimeImmutable('2026-01-02 03:04:00.120', $utc)));
        self::assertSame('2026-01-02T03:04:05.123456', Sheet::javaLocalDateTime(new \DateTimeImmutable('2026-01-02 03:04:05.123456', $utc)));
    }

    public function testGeneratedDecimalAndBooleanColumns(): void
    {
        $sheet = new Sheet('数据', ['金额', '开关']);
        $sheet->add(Cell::decimal('123.45'), Cell::boolean(true));
        $sheet->add(Cell::decimal(null), Cell::boolean(false));
        $xml = self::unzip($sheet->xlsx())['xl/worksheets/sheet1.xml'];
        self::assertStringContainsString('<c r="A2"><v>123.45</v></c>', $xml);
        self::assertStringContainsString('<c r="B2" t="b"><v>1</v></c>', $xml);
        self::assertStringContainsString('<c r="B3" t="b"><v>0</v></c>', $xml);
        self::assertStringNotContainsString('<c r="A3"', $xml);
        $this->expectException(ExcelException::class);
        Cell::decimal('1</v>');
    }

    public function testExcelSerial(): void
    {
        // POI DateUtil#getExcelDate：1900-03-01 为 61，时间部分按毫秒
        self::assertSame(61.0, Sheet::excelSerial(new \DateTimeImmutable('1900-03-01 00:00:00', new \DateTimeZone('UTC'))));
        self::assertSame(46364.5, Sheet::excelSerial(new \DateTimeImmutable('2026-12-08 12:00:00', new \DateTimeZone('Asia/Shanghai'))));
    }

    public function testColumnNames(): void
    {
        foreach ([0 => 'A', 25 => 'Z', 26 => 'AA', 701 => 'ZZ', 702 => 'AAA'] as $index => $name) {
            self::assertSame($name, Sheet::columnName($index));
            self::assertSame($index, XlsxReader::columnIndex($name . '12'));
        }
    }

    public function testWriteCellsStylesAndWidths(): void
    {
        $id = 9007199254740993;
        $sheet = new Sheet('数据 & <列表>', ['编号', '名称', '状态', '创建时间']);
        $sheet->add(
            Cell::long($id),
            Cell::text("a\x01_x0041_<b>"),
            Cell::int(1),
            Cell::dateTime(new \DateTimeImmutable('2026-01-02 03:04:05', new \DateTimeZone('UTC'))),
        );
        $sheet->add(Cell::empty(), Cell::text(str_repeat('长', 100)), Cell::int(null), Cell::dateTime(null));
        $content = $sheet->xlsx();
        $files = self::unzip($content);

        self::assertStringContainsString('name="数据 &amp; &lt;列表&gt;"', $files['xl/workbook.xml']);
        $sheetXml = $files['xl/worksheets/sheet1.xml'];
        // 编号：表头 6 字节、值 16 字节 → 18；名称：300 字节 → 255 封顶；状态：6 → 8；创建时间：12 与 19 → 21
        foreach ([
            '<col min="1" max="1" width="18" customWidth="1"/>',
            '<col min="2" max="2" width="255" customWidth="1"/>',
            '<col min="3" max="3" width="8" customWidth="1"/>',
            '<col min="4" max="4" width="21" customWidth="1"/>',
            '<dimension ref="A1:D3"/>',
            '<c r="A1" s="1" t="s">',
            '<c r="C2"><v>1</v></c>',
            '<c r="D2" s="2"><v>46024.12783564815</v></c>',
            '<row r="3"><c r="B3" t="s">',
        ] as $want) {
            self::assertStringContainsString($want, $sheetXml);
        }
        // null 不写单元格
        self::assertStringNotContainsString('r="A3"', $sheetXml);
        self::assertStringNotContainsString('r="C3"', $sheetXml);
        self::assertStringContainsString('a_x0001__x005F_x0041_&lt;b&gt;', $files['xl/sharedStrings.xml']);

        // 写出的文件能读回：Long 为文本、控制字符与 _xHHHH_ 原文还原
        $rows = XlsxReader::read($content);
        self::assertCount(2, $rows);
        self::assertSame("a\x01_x0041_<b>", $rows[0]->string('名称'));
        self::assertSame($id, $rows[0]->long('编号'));
        self::assertSame('1', $rows[0]->string('状态'));
        self::assertNull($rows[0]->text('状态'));
        self::assertNull($rows[1]->long('编号'));
    }

    public function testRowColumnCountMismatch(): void
    {
        $this->expectException(\InvalidArgumentException::class);
        (new Sheet('数据', ['a', 'b']))->add(Cell::text('x'));
    }

    public function testCellTooLong(): void
    {
        $sheet = new Sheet('数据', ['内容']);
        $sheet->add(Cell::text(str_repeat('😀', 16384)));
        $this->expectException(ExcelException::class);
        $sheet->xlsx();
    }

    public function testWriteResponse(): void
    {
        $sheet = new Sheet('数据', ['名称']);
        $sheet->add(Cell::text('x'));
        $response = ExcelResponses::write('API 访问日志.xls', $sheet);

        self::assertSame(200, $response->getCode());
        self::assertSame('attachment;filename=API+%E8%AE%BF%E9%97%AE%E6%97%A5%E5%BF%97.xls', $response->getHeader('Content-Disposition'));
        self::assertSame('application/vnd.ms-excel;charset=UTF-8', $response->getHeader('Content-Type'));
    }

    public function testUrlEncodeFollowsJavaUrlEncoder(): void
    {
        self::assertSame('a+b*c%7E.-_', ExcelResponses::urlEncode('a b*c~.-_'));
    }
}
