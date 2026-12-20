<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 登录日志的类型（LoginLogTypeEnum）。
 */
final class LoginLogType
{
    /** 使用账号登录。 */
    public const int LOGIN_USERNAME = 100;
    /** 使用社交登录。 */
    public const int LOGIN_SOCIAL = 101;
    /** 使用手机登录。 */
    public const int LOGIN_MOBILE = 103;
    /** 使用短信登录。 */
    public const int LOGIN_SMS = 104;
    /** 使用扫码登录。 */
    public const int LOGIN_QRCODE = 105;
    /** 自己主动登出。 */
    public const int LOGOUT_SELF = 200;
    /** 强制退出。 */
    public const int LOGOUT_DELETE = 202;
}
