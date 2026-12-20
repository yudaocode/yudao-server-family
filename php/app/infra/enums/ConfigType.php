<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 参数配置的类型（ConfigTypeEnum）。
 */
final class ConfigType
{
    /** 系统内置。 */
    public const int SYSTEM = 1;
    /** 自定义。 */
    public const int CUSTOM = 2;
}
