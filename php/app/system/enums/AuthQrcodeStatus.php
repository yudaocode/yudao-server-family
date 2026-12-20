<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 扫码登录的二维码状态（AuthQrcodeStatusEnum）。
 */
final class AuthQrcodeStatus
{
    /** 等待手机确认。 */
    public const int WAITING = 0;
    /** 手机已确认，等待电脑领取。 */
    public const int CONFIRMED = 1;
}
