<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\ValueKind;

/**
 * 导入的一行；按表头文字取列。
 */
final readonly class Row
{
    /**
     * @param array<array-key, int> $columns 表头文字 → 列下标
     * @param list<CellValue> $cells
     */
    public function __construct(
        private array $columns,
        private array $cells,
    ) {}

    /**
     * 表头行各列的文字，空单元格略过，同名时取第一列。
     *
     * @param list<CellValue> $header
     * @return array<array-key, int> 表头文字 → 列下标
     */
    public static function columns(array $header): array
    {
        $columns = [];
        foreach ($header as $index => $cell) {
            $name = $cell->kind === ValueKind::NUMBER ? JavaNumbers::plainString($cell->text) : $cell->text;
            if ($name !== '') {
                $columns[$name] ??= $index;
            }
        }

        return $columns;
    }

    private function cell(string $header): CellValue
    {
        $index = $this->columns[$header] ?? null;
        if ($index === null || $index >= count($this->cells)) {
            return new CellValue();
        }

        return $this->cells[$index];
    }

    /**
     * Java String 字段：文本原样，数值按 BigDecimal#toPlainString（整数不带小数点），布尔为 true/false；空单元格为 null。
     */
    public function string(string $header): ?string
    {
        $cell = $this->cell($header);

        return match ($cell->kind) {
            ValueKind::STRING, ValueKind::BOOL => $cell->text,
            ValueKind::NUMBER => JavaNumbers::plainString($cell->text),
            ValueKind::EMPTY => null,
        };
    }

    /**
     * 字典列的原文：只取文本单元格（Fesod ReadCellData#getStringValue，数值与布尔单元格为 null）。
     */
    public function text(string $header): ?string
    {
        $cell = $this->cell($header);

        return $cell->kind === ValueKind::STRING ? $cell->text : null;
    }

    /**
     * Java Long 字段：数值与文本都按 `new BigDecimal(原文).longValue()`（Fesod NumberUtils#parseLong），只取整数部分；无法
     * 转换时报错（Fesod 抛 ExcelDataConvertException，Java 按系统异常响应）。
     */
    public function long(string $header): ?int
    {
        $cell = $this->cell($header);

        return match ($cell->kind) {
            ValueKind::EMPTY => null,
            ValueKind::NUMBER, ValueKind::STRING => JavaNumbers::longValue($cell->text)
                ?? throw new ExcelException(sprintf('Excel 列「%s」的值(%s) 不能转换为 Long', $header, $cell->text)),
            ValueKind::BOOL => throw new ExcelException(sprintf('Excel 列「%s」的布尔值不能转换为 Long', $header)),
        };
    }
}
