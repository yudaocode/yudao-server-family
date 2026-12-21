<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\ExcelException;
use app\framework\excel\XlsxReader;
use app\framework\excel\ZipWriter;
use PHPUnit\Framework\TestCase;

final class XlsxReaderTest extends TestCase
{
    public function testReadSheetsHeadersAndCellTypes(): void
    {
        $shared = [
            '<si><t>登录名称</t></si>',
            '<si><r><t>部门</t></r><r><t>编号</t></r><rPh><t>ぶ</t></rPh></si>',
            '<si><t xml:space="preserve">  yunai  </t></si>',
            '<si><t>男</t></si>',
            '<si><t>   </t></si>',
        ];
        $first = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><t>性别</t></is></c>'
            . '<c r="D1" t="inlineStr"><is><t>登录名称</t></is></c></row>'
            . '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>1.9E1</v></c><c r="C2" t="s"><v>3</v></c><c r="D2" t="str"><v>second</v></c></row>'
            . '<row r="3"><c r="A3" t="s"><v>4</v></c><c r="C3" t="e"><v>#N/A</v></c></row>'
            . '<row r="5"><c t="b"><v>1</v></c><c><v>0.000123</v></c><c t="inlineStr"><is><t>15601691300</t></is></c></row>';
        // 第二个工作表的表头与第一个不同；只有表头的工作表没有数据
        $second = '<row r="1"><c r="B1" t="inlineStr"><is><t>登录名称</t></is></c></row><row r="2"><c r="B2" t="inlineStr"><is><t>other</t></is></c></row>';
        $rows = XlsxReader::read(XlsxFixture::build($shared, $first, $second, '<row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>'));

        // 第三行含错误格，保留错误文本。
        self::assertCount(4, $rows);
        // 同名表头取第一列；文本去首尾空白
        self::assertSame('yunai', $rows[0]->string('登录名称'));
        self::assertSame(19, $rows[0]->long('部门编号'));
        self::assertSame('男', $rows[0]->text('性别'));
        self::assertNull($rows[1]->string('登录名称'));
        self::assertSame('#N/A', $rows[1]->string('性别'));
        self::assertSame('true', $rows[2]->string('登录名称'));
        self::assertSame('0.000123', $rows[2]->string('部门编号'));
        // 文本数字转 Long
        self::assertSame(15601691300, $rows[2]->long('性别'));
        self::assertSame('other', $rows[3]->string('登录名称'));
        self::assertNull($rows[3]->long('部门编号'));

        $bad = XlsxFixture::build([], '<row r="1"><c r="A1" t="inlineStr"><is><t>部门编号</t></is></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>1.5</t></is></c></row>');
        $badRows = XlsxReader::read($bad);
        $this->expectException(ExcelException::class);
        $badRows[0]->long('部门编号');
    }

    public function testErrorCellsKeepTextAndRejectNumericConversion(): void
    {
        foreach (['#N/A', '#DIV/0!'] as $error) {
            $sheet = '<row r="1"><c r="A1" t="inlineStr"><is><t>账号</t></is></c><c r="B1" t="inlineStr"><is><t>部门编号</t></is></c></row>'
                . '<row r="2"><c r="A2" t="e"><v>' . $error . '</v></c><c r="B2" t="e"><v>' . $error . '</v></c></row>';
            $rows = XlsxReader::read(XlsxFixture::build([], $sheet));
            self::assertCount(1, $rows);
            self::assertSame($error, $rows[0]->string('账号'));
            try {
                $rows[0]->long('部门编号');
                self::fail('错误格不能当作空白部门编号');
            } catch (ExcelException $e) {
                self::assertStringContainsString($error, $e->getMessage());
            }
        }
    }

    public function testTrimFollowsJavaStringTrim(): void
    {
        // String#trim（Fesod autoTrim）只去首尾不大于 U+0020 的字符：制表、换行去掉；不换行空格 U+00A0、全角空格 U+3000 保留
        $text = static fn(string $ref, string $value): string => '<c r="' . $ref . '" t="inlineStr"><is><t xml:space="preserve">' . $value . '</t></is></c>';
        $sheet = '<row r="1">' . $text('A1', "\t登录名称 ") . '</row>'
            . '<row r="2">' . $text('A2', "\t\n a\u{00A0}") . '</row>'
            . '<row r="3">' . $text('A3', "\u{3000}b\u{3000}") . '</row>'
            . '<row r="4">' . $text('A4', " \t\n ") . '</row>';
        $rows = XlsxReader::read(XlsxFixture::build([], $sheet));

        self::assertCount(2, $rows);
        self::assertSame("a\u{00A0}", $rows[0]->string('登录名称'));
        self::assertSame("\u{3000}b\u{3000}", $rows[1]->string('登录名称'));
    }

    public function testEmptyAndUnsupportedFiles(): void
    {
        self::assertSame([], XlsxReader::read(''));
        try {
            XlsxReader::read("\xD0\xCF\x11\xE0 xls");
            self::fail('xls 应报错');
        } catch (ExcelException $e) {
            self::assertSame('只支持 xlsx 格式的 Excel 文件', $e->getMessage());
        }
        $this->expectException(ExcelException::class);
        XlsxReader::read('PK not a zip');
    }

    public function testBrokenSheetFailsWholeWorkbook(): void
    {
        $good = '<row r="1"><c r="A1" t="inlineStr"><is><t>a</t></is></c></row>';
        $this->expectException(ExcelException::class);
        // 第二个工作表结束标签不匹配：整体失败
        XlsxReader::read(XlsxFixture::build([], $good, '<row r="1"><c r="A1"><v>1</v></row></c>'));
    }

    public function testSharedStringIndexOutOfRange(): void
    {
        $this->expectException(ExcelException::class);
        XlsxReader::read(XlsxFixture::build([], '<row r="1"><c r="A1" t="s"><v>7</v></c></row>'));
    }

    public function testInflateRatioLimit(): void
    {
        $content = ZipWriter::build(['xl/media/big.bin' => str_repeat("\0", 2 << 20)]);
        try {
            XlsxReader::read($content);
            self::fail('压缩比超限应报错');
        } catch (ExcelException $e) {
            self::assertStringContainsString('压缩比', $e->getMessage());
        }
    }

    public function testDecodeEscapes(): void
    {
        self::assertSame("a\x01_x0041_", XlsxReader::decodeEscapes('a_x0001__x005F_x0041_'));
    }
}
