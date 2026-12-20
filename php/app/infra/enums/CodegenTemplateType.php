<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 代码生成的模板类型（CodegenTemplateTypeEnum）。
 */
final class CodegenTemplateType
{
    /** 单表（增删改查）。 */
    public const int ONE = 1;
    /** 树表（增删改查）。 */
    public const int TREE = 2;
    /** 主子表 - 主表 - 普通模式。 */
    public const int MASTER_NORMAL = 10;
    /** 主子表 - 主表 - ERP 模式。 */
    public const int MASTER_ERP = 11;
    /** 主子表 - 主表 - 内嵌模式。 */
    public const int MASTER_INNER = 12;
    /** 主子表 - 子表。 */
    public const int SUB = 15;
}
