<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\CellKind;

/**
 * 导出的一个单元格。EMPTY 对应 Java 字段为 null（不写单元格）。
 */
final readonly class Cell
{
    private function __construct(
        public CellKind $kind,
        public string $text = '',
        public int|string $number = 0,
        public ?\DateTimeInterface $time = null,
    ) {}

    public static function empty(): self
    {
        return new self(CellKind::EMPTY);
    }

    /**
     * Java String：文本单元格；null 为空单元格。
     */
    public static function text(?string $value): self
    {
        return $value === null ? self::empty() : new self(CellKind::TEXT, $value);
    }

    /**
     * Java Long：写成文本，避免 Excel 按双精度丢失精度（LongStringConverter）；null 为空单元格。
     */
    public static function long(?int $value): self
    {
        return $value === null ? self::empty() : new self(CellKind::TEXT, (string) $value);
    }

    /**
     * Java Integer：数值单元格；null 为空单元格。
     */
    public static function int(?int $value): self
    {
        return $value === null ? self::empty() : new self(CellKind::NUMBER, number: $value);
    }

    /** 数据库 DECIMAL 保留十进制文本，直接写入数值单元格前校验。 */
    public static function decimal(?string $value): self
    {
        if ($value === null) {
            return self::empty();
        }
        if (!is_numeric($value)) {
            throw new ExcelException('无效的数值单元格');
        }

        return new self(CellKind::NUMBER, number: $value);
    }

    public static function boolean(?bool $value): self
    {
        return $value === null ? self::empty() : new self(CellKind::BOOLEAN, number: (int) $value);
    }

    /**
     * Java LocalDateTime：日期单元格，按墙上时间（对象自带的时区）写入；null 为空单元格。
     */
    public static function dateTime(?\DateTimeInterface $value): self
    {
        return $value === null ? self::empty() : new self(CellKind::DATE_TIME, time: $value);
    }
}
