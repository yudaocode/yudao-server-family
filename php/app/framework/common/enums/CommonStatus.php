<?php

declare(strict_types=1);

namespace app\framework\common\enums;

/**
 * 通用状态（CommonStatusEnum）。
 */
final class CommonStatus
{
    /** 开启。 */
    public const int ENABLE = 0;
    /** 关闭。 */
    public const int DISABLE = 1;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [self::ENABLE, self::DISABLE];
}
