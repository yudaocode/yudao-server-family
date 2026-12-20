<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 代码生成字段的列表查询条件（CodegenColumnListConditionEnum）。
 */
final class CodegenColumnListCondition
{
    public const string EQ = '=';
    public const string NE = '!=';
    public const string GT = '>';
    public const string GTE = '>=';
    public const string LT = '<';
    public const string LTE = '<=';
    public const string LIKE = 'LIKE';
    public const string BETWEEN = 'BETWEEN';
}
