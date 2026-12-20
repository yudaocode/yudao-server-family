<?php

declare(strict_types=1);

namespace app\framework\excel\enums;

/**
 * 导入读到的单元格值的类型（Fesod CellDataTypeEnum）。
 */
enum ValueKind
{
    case EMPTY;
    case STRING;
    case NUMBER;
    case BOOL;
}
