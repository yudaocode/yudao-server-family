<?php

declare(strict_types=1);

namespace app\system;

/**
 * System 模块用到的 Java 枚举取值（CommonStatusEnum、LoginLogTypeEnum、LoginResultEnum、MenuTypeEnum、RoleCodeEnum、
 * OAuth2ClientConstants）。
 */
final class Enums
{
    public const int STATUS_ENABLE = 0;
    public const int STATUS_DISABLE = 1;

    public const int LOGIN_LOG_TYPE_USERNAME = 100;
    public const int LOGIN_LOG_TYPE_SOCIAL = 101;
    public const int LOGIN_LOG_TYPE_MOBILE = 103;
    public const int LOGIN_LOG_TYPE_QRCODE = 105;
    public const int LOGIN_LOG_TYPE_LOGOUT = 200;
    public const int LOGIN_LOG_TYPE_LOGOUT_DELETE = 202;

    /** SmsSceneEnum：管理后台短信登录、找回密码。 */
    public const int SMS_SCENE_ADMIN_LOGIN = 21;
    public const int SMS_SCENE_ADMIN_RESET_PASSWORD = 23;

    public const int LOGIN_RESULT_SUCCESS = 0;
    public const int LOGIN_RESULT_BAD_CREDENTIALS = 10;
    public const int LOGIN_RESULT_USER_DISABLED = 20;
    public const int LOGIN_RESULT_CAPTCHA_CODE_ERROR = 31;

    public const int MENU_TYPE_DIR = 1;
    public const int MENU_TYPE_MENU = 2;
    public const int MENU_TYPE_BUTTON = 3;
    public const int MENU_ID_ROOT = 0;

    public const string ROLE_CODE_SUPER_ADMIN = 'super_admin';

    public const string OAUTH2_CLIENT_ID_DEFAULT = 'default';

    /** SocialTypeEnum 的取值（@InEnum(SocialTypeEnum)）。 */
    public const array SOCIAL_TYPES = [10, 20, 30, 31, 32, 34, 40, 50, 60];

    /** UserTypeEnum 的取值（@InEnum(UserTypeEnum)）：会员、管理员。 */
    public const array USER_TYPES = [1, 2];

    /** CommonStatusEnum 的取值。 */
    public const array STATUSES = [0, 1];
}
