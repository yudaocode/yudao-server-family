<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\DictLookup;
use app\framework\excel\enums\CellKind;
use app\framework\excel\ExcelException;
use PHPUnit\Framework\TestCase;

final class DictConvertTest extends TestCase
{
    public function testMultiDictConvertsTheEntireListOrWritesEmptyText(): void
    {
        self::assertSame('开启、关闭', DictConvert::multiCell(self::dicts(), 'status', [' 0', null, 1])->text);
        self::assertSame('', DictConvert::multiCell(self::dicts(), 'status', [0, 9])->text);
        self::assertSame(CellKind::EMPTY, DictConvert::multiCell(self::dicts(), 'status', null)->kind);
    }

    private static function dicts(): DictLookup
    {
        return new class implements DictLookup {
            /** @var array<string, list<array{0: string, 1: string}>> */
            private const array DATA = [
                'status' => [['0', '开启'], ['1', '关闭'], ['1', '重复']],
                'bool' => [['true', '是'], ['x', '非整数']],
            ];

            public function label(string $dictType, string $value): ?string
            {
                foreach (self::DATA[$dictType] ?? [] as [$v, $l]) {
                    if ($v === $value) {
                        return $l;
                    }
                }

                return null;
            }

            public function value(string $dictType, string $label): ?string
            {
                foreach (self::DATA[$dictType] ?? [] as [$v, $l]) {
                    if ($l === $label) {
                        return $v;
                    }
                }

                return null;
            }
        };
    }

    public function testCell(): void
    {
        $dicts = self::dicts();
        self::assertEquals(Cell::text('关闭'), DictConvert::cell($dicts, 'status', 1));
        self::assertEquals(Cell::text('开启'), DictConvert::cell($dicts, 'status', 0));
        // 找不到标签写空串文本
        self::assertEquals(Cell::text(''), DictConvert::cell($dicts, 'status', 9));
        self::assertEquals(Cell::text('是'), DictConvert::cell($dicts, 'bool', true));
        // null 不调用转换器，为空单元格
        self::assertSame(CellKind::EMPTY, DictConvert::cell($dicts, 'status', null)->kind);
    }

    public function testToInt(): void
    {
        $dicts = self::dicts();
        // 同值多条取第一条数据的值
        self::assertSame(1, DictConvert::toInt($dicts, 'status', '重复'));
        self::assertNull(DictConvert::toInt($dicts, 'status', '无'));
        self::assertNull(DictConvert::toInt($dicts, 'status', null));
    }

    public function testToIntRejectsNonInteger(): void
    {
        $this->expectException(ExcelException::class);
        DictConvert::toInt(self::dicts(), 'bool', '非整数');
    }
}
