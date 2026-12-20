<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 菜单的类型（MenuTypeEnum）。
 */
final class MenuType
{
    /** 目录。 */
    public const int DIR = 1;
    /** 菜单。 */
    public const int MENU = 2;
    /** 按钮。 */
    public const int BUTTON = 3;
}
