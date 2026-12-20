<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * 从分页结果的行（`array<string, mixed>`，字段名同 Java RespVO）取值，转成导出单元格；null 与类型不符的值为空单元格。
 */
final class MixedCells
{
    public static function text(mixed $value): Cell
    {
        return Cell::text(is_scalar($value) ? (string) $value : null);
    }

    public static function long(mixed $value): Cell
    {
        return Cell::long(is_int($value) ? $value : null);
    }

    public static function int(mixed $value): Cell
    {
        return Cell::int(is_int($value) ? $value : null);
    }

    public static function dateTime(mixed $value): Cell
    {
        return Cell::dateTime($value instanceof \DateTimeInterface ? $value : null);
    }

    /**
     * 字典列的字段值（整数、字符串或布尔）；其它类型为 null。
     */
    public static function dictValue(mixed $value): int|string|bool|null
    {
        return is_int($value) || is_string($value) || is_bool($value) ? $value : null;
    }
}
