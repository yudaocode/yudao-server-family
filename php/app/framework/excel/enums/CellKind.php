<?php

declare(strict_types=1);

namespace app\framework\excel\enums;

/**
 * 导出单元格的类型，按 Java 字段类型：Long 与 String 写文本，Integer 写数值，LocalDateTime 写日期，null 不写。
 */
enum CellKind
{
    case EMPTY;
    case TEXT;
    case NUMBER;
    case BOOLEAN;
    case DATE_TIME;
}
