<?php

declare(strict_types=1);

namespace app\system;

use app\framework\exception\ErrorCode as Code;

/**
 * System 模块错误码，数值和文案与 Java system ErrorCodeConstants 一致，只列出已用到的项。
 */
final class ErrorCode
{
    public static function authLoginBadCredentials(): Code
    {
        return new Code(1_002_000_000, '登录失败，账号密码不正确');
    }

    public static function authLoginUserDisabled(): Code
    {
        return new Code(1_002_000_001, '登录失败，账号被禁用');
    }

    public static function authLoginCaptchaCodeError(): Code
    {
        return new Code(1_002_000_004, '验证码不正确，原因：{}');
    }

    public static function tenantNotExists(): Code
    {
        return new Code(1_002_015_000, '租户不存在');
    }

    public static function tenantDisable(): Code
    {
        return new Code(1_002_015_001, '名字为【{}】的租户已被禁用');
    }

    public static function tenantExpire(): Code
    {
        return new Code(1_002_015_002, '名字为【{}】的租户已过期');
    }

    public static function oauth2ClientNotExists(): Code
    {
        return new Code(1_002_020_000, 'OAuth2 客户端不存在');
    }

    public static function oauth2ClientDisable(): Code
    {
        return new Code(1_002_020_002, 'OAuth2 客户端已禁用');
    }
}
