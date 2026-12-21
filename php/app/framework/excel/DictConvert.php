<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\dict\DictLookup;

/**
 * Java DictConvert（@DictFormat 字段的 Excel 转换器）。
 */
final class DictConvert
{
    /**
     * convertToExcelData：找不到标签时写空串文本，否则写第一条值相同的数据的标签。值为 null 时 Fesod 不调用转换器
     * （DictConvert 不是 NullableObjectConverter），为空单元格。value 按 String#valueOf 与字典值比较。
     */
    public static function cell(DictLookup $dicts, string $dictType, int|string|bool|null $value): Cell
    {
        if ($value === null) {
            return Cell::empty();
        }
        $text = is_bool($value) ? ($value ? 'true' : 'false') : (string) $value;

        return Cell::text($dicts->label($dictType, $text) ?? '');
    }

    /**
     * MultiDictConvert：忽略空项；有一项找不到标签时整格为空串。
     *
     * @param list<mixed>|null $values
     */
    public static function multiCell(DictLookup $dicts, string $dictType, ?array $values): Cell
    {
        if ($values === null) {
            return Cell::empty();
        }
        $labels = [];
        foreach ($values as $value) {
            $text = trim((string) $value);
            if ($text === '') {
                continue;
            }
            $label = $dicts->label($dictType, $text);
            if ($label === null) {
                return Cell::text('');
            }
            $labels[] = $label;
        }

        return Cell::text(implode('、', $labels));
    }

    /**
     * convertToJavaData（Integer 字段）：按标签找第一条数据的值再转成整数；label 为 null 或找不到时为 null。值不是整数时
     * 报错（Convert 抛异常，Java 按系统异常响应）。
     */
    public static function toInt(DictLookup $dicts, string $dictType, ?string $label): ?int
    {
        if ($label === null) {
            return null;
        }
        $value = $dicts->value($dictType, $label);
        if ($value === null) {
            return null;
        }

        return JavaNumbers::parseInt($value)
            ?? throw new ExcelException(sprintf('字典 %s 的值 "%s" 不能转换为 Integer', $dictType, $value));
    }
}
