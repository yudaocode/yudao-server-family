<?php

declare(strict_types=1);

namespace app\framework\common\enums;

/**
 * 终端（TerminalEnum）。
 */
final class Terminal
{
    /** 未知：无法解析到终端时使用。 */
    public const int UNKNOWN = 0;
    /** 微信小程序。 */
    public const int WECHAT_MINI_PROGRAM = 10;
    /** 微信公众号。 */
    public const int WECHAT_WAP = 11;
    /** H5 网页。 */
    public const int H5 = 20;
    /** 手机 App。 */
    public const int APP = 31;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [self::UNKNOWN, self::WECHAT_MINI_PROGRAM, self::WECHAT_WAP, self::H5, self::APP];
}
