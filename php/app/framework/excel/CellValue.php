<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\ValueKind;

/**
 * 导入读到的一个单元格：文本；数值为 `<v>` 原文；布尔为 "true"/"false"。
 */
final readonly class CellValue
{
    public function __construct(
        public ValueKind $kind = ValueKind::EMPTY,
        public string $text = '',
    ) {}
}
