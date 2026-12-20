<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 登录结果（LoginResultEnum）。
 */
final class LoginResult
{
    /** 成功。 */
    public const int SUCCESS = 0;
    /** 账号或密码不正确。 */
    public const int BAD_CREDENTIALS = 10;
    /** 用户被禁用。 */
    public const int USER_DISABLED = 20;
    /** 图片验证码不存在。 */
    public const int CAPTCHA_NOT_FOUND = 30;
    /** 图片验证码不正确。 */
    public const int CAPTCHA_CODE_ERROR = 31;
}
