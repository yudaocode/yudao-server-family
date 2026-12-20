<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 角色的数据范围（DataScopeEnum）。
 */
final class DataScope
{
    /** 全部数据权限。 */
    public const int ALL = 1;
    /** 指定部门数据权限。 */
    public const int DEPT_CUSTOM = 2;
    /** 部门数据权限。 */
    public const int DEPT_ONLY = 3;
    /** 部门及以下数据权限。 */
    public const int DEPT_AND_CHILD = 4;
    /** 仅本人数据权限。 */
    public const int SELF = 5;
}
