<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 短信验证码的发送场景（SmsSceneEnum）：场景编号与对应的模板编码。
 */
final class SmsScene
{
    /** user-sms-login：会员用户 - 手机号登陆。 */
    public const int MEMBER_LOGIN = 1;
    /** user-update-mobile：会员用户 - 修改手机。 */
    public const int MEMBER_UPDATE_MOBILE = 2;
    /** user-update-password：会员用户 - 修改密码。 */
    public const int MEMBER_UPDATE_PASSWORD = 3;
    /** user-reset-password：会员用户 - 忘记密码。 */
    public const int MEMBER_RESET_PASSWORD = 4;
    /** user-sms-register：会员用户 - 手机号注册。 */
    public const int MEMBER_REGISTER = 5;
    /** admin-sms-login：后台用户 - 手机号登录。 */
    public const int ADMIN_MEMBER_LOGIN = 21;
    /** admin-sms-register：后台用户 - 手机号注册。 */
    public const int ADMIN_MEMBER_REGISTER = 22;
    /** admin-reset-password：后台用户 - 忘记密码。 */
    public const int ADMIN_MEMBER_RESET_PASSWORD = 23;

    /** @var array<int, string> 场景编号到模板编码。 */
    public const array TEMPLATE_CODES = [
        self::MEMBER_LOGIN => 'user-sms-login',
        self::MEMBER_UPDATE_MOBILE => 'user-update-mobile',
        self::MEMBER_UPDATE_PASSWORD => 'user-update-password',
        self::MEMBER_RESET_PASSWORD => 'user-reset-password',
        self::MEMBER_REGISTER => 'user-sms-register',
        self::ADMIN_MEMBER_LOGIN => 'admin-sms-login',
        self::ADMIN_MEMBER_REGISTER => 'admin-sms-register',
        self::ADMIN_MEMBER_RESET_PASSWORD => 'admin-reset-password',
    ];
}
