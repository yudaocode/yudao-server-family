<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 角色的类型（RoleTypeEnum）。
 */
final class RoleType
{
    /** 内置角色。 */
    public const int SYSTEM = 1;
    /** 自定义角色。 */
    public const int CUSTOM = 2;
}
