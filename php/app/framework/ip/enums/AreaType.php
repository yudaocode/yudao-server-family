<?php

declare(strict_types=1);

namespace app\framework\ip\enums;

/**
 * 区域类型（AreaTypeEnum）。
 */
final class AreaType
{
    /** 国家。 */
    public const int COUNTRY = 1;
    /** 省份。 */
    public const int PROVINCE = 2;
    /** 城市。 */
    public const int CITY = 3;
    /** 地区：县、镇、区等。 */
    public const int DISTRICT = 4;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [self::COUNTRY, self::PROVINCE, self::CITY, self::DISTRICT];
}
