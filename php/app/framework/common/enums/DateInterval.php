<?php

declare(strict_types=1);

namespace app\framework\common\enums;

/**
 * 时间间隔（DateIntervalEnum）。
 */
final class DateInterval
{
    /** 小时：字典里没有这一项。 */
    public const int HOUR = 0;
    /** 天。 */
    public const int DAY = 1;
    /** 周。 */
    public const int WEEK = 2;
    /** 月。 */
    public const int MONTH = 3;
    /** 季度。 */
    public const int QUARTER = 4;
    /** 年。 */
    public const int YEAR = 5;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [self::HOUR, self::DAY, self::WEEK, self::MONTH, self::QUARTER, self::YEAR];
}
