using Yudao.Framework.Common;

namespace Yudao.Module.System.Enums;

/// <summary>
/// System 错误码，数值和文案与 Java <c>ErrorCodeConstants</c>（9be291b8）一致，只列出已用到的项。
/// </summary>
public static class ErrorCodeConstants
{
    // ========== AUTH 模块 1-002-000-000 ==========
    public static readonly ErrorCode AuthLoginBadCredentials = new(1_002_000_000, "登录失败，账号密码不正确");
    public static readonly ErrorCode AuthLoginUserDisabled = new(1_002_000_001, "登录失败，账号被禁用");
    public static readonly ErrorCode AuthLoginCaptchaCodeError = new(1_002_000_004, "验证码不正确，原因：{}");

    // ========== 租户信息 1-002-015-000 ==========
    public static readonly ErrorCode TenantNotExists = new(1_002_015_000, "租户不存在");
    public static readonly ErrorCode TenantDisable = new(1_002_015_001, "名字为【{}】的租户已被禁用");
    public static readonly ErrorCode TenantExpire = new(1_002_015_002, "名字为【{}】的租户已过期");

    // ========== OAuth2 客户端 1-002-020-000 ==========
    public static readonly ErrorCode OAuth2ClientNotExists = new(1_002_020_000, "OAuth2 客户端不存在");
    public static readonly ErrorCode OAuth2ClientDisable = new(1_002_020_002, "OAuth2 客户端已禁用");
}

/// <summary>
/// System 用到的枚举取值（CommonStatusEnum、LoginLogTypeEnum、LoginResultEnum、MenuTypeEnum、RoleCodeEnum、OAuth2ClientConstants）。
/// </summary>
public static class SystemEnums
{
    public const int StatusEnable = 0;
    public const int StatusDisable = 1;

    public const long LoginLogTypeUsername = 100;
    public const long LoginLogTypeMobile = 103;
    public const long LoginLogTypeLogout = 200;

    public const int LoginResultSuccess = 0;
    public const int LoginResultBadCredentials = 10;
    public const int LoginResultUserDisabled = 20;
    public const int LoginResultCaptchaCodeError = 31;

    public const int MenuTypeDir = 1;
    public const int MenuTypeMenu = 2;
    public const int MenuTypeButton = 3;
    public const long MenuIdRoot = 0;

    public const string RoleCodeSuperAdmin = "super_admin";

    public const string OAuth2ClientIdDefault = "default";

    /// <summary>SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。</summary>
    public static readonly int[] SocialTypes = [10, 20, 30, 31, 32, 34, 40, 50, 60];
}
