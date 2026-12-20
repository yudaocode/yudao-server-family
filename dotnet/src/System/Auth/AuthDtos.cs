using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using IValidatableObject = System.ComponentModel.DataAnnotations.IValidatableObject;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Social;

namespace Yudao.Module.System.Auth;

/// <summary>
/// 管理后台 - 账号密码登录 Request VO。校验特性与文案取自 Java AuthLoginReqVO（含父类 CaptchaVerificationReqVO；
/// captchaVerification 只在开启验证码时按 CodeEnableGroup 校验，由 Service 判断）。属性按 Java 字段声明顺序排列。
/// </summary>
public sealed class AuthLoginReqVO : IValidatableObject
{
    public string? CaptchaVerification { get; set; }

    [NotEmpty("登录账号不能为空")]
    [Length(4, 30, "账号长度为 4-30 位")]
    [Pattern("^[a-zA-Z0-9]{4,30}$", "账号格式为数字以及字母")]
    public string? Username { get; set; }

    [NotEmpty("密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }

    [InEnum(10, 20, 30, 31, 32, 34, 40, 50, 60)]
    public int? SocialType { get; set; }

    public string? SocialCode { get; set; }

    public string? SocialState { get; set; }

    /// <summary>
    /// Java @AssertTrue 的 isSocialCodeValid、isSocialState；另限制授权码、state 的长度（见 <see cref="SocialAuthParams"/>）。
    /// </summary>
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (SocialType is not null && string.IsNullOrEmpty(SocialCode))
        {
            yield return new ValidationResult("授权码不能为空", ["socialCodeValid"]);
        }
        if (SocialType is not null && string.IsNullOrEmpty(SocialState))
        {
            yield return new ValidationResult("授权 state 不能为空", ["socialStateValid"]);
        }
        foreach (var result in SocialAuthParams.Validate(SocialCode, SocialState))
        {
            yield return result;
        }
    }
}

public sealed class AuthSocialLoginReqVO : IValidatableObject
{
    [NotNull("社交平台的类型不能为空")]
    [InEnum(10, 20, 30, 31, 32, 34, 40, 50, 60)]
    public int? Type { get; set; }

    [NotEmpty("授权码不能为空")]
    public string? Code { get; set; }

    [NotEmpty("state 不能为空")]
    public string? State { get; set; }

    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext) => SocialAuthParams.Validate(Code, State);
}

/// <summary>
/// 管理后台 - 登录 Response VO。
/// </summary>
public sealed class AuthLoginRespVO
{
    public long UserId { get; init; }

    public string AccessToken { get; init; } = "";

    public string RefreshToken { get; init; } = "";

    public DateTime ExpiresTime { get; init; }
}

/// <summary>
/// 管理后台 - 登录用户的权限信息 Response VO。
/// </summary>
public sealed class AuthPermissionInfoRespVO
{
    public required UserVO User { get; init; }

    public IReadOnlyList<string> Roles { get; init; } = [];

    public IReadOnlyList<string> Permissions { get; init; } = [];

    public IReadOnlyList<MenuVO> Menus { get; init; } = [];

    /// <summary>
    /// 用户信息 VO。
    /// </summary>
    public sealed class UserVO
    {
        public long Id { get; init; }

        public string Nickname { get; init; } = "";

        public string? Avatar { get; init; }

        public long? DeptId { get; init; }

        public string Username { get; init; } = "";

        public string? Email { get; init; }
    }

    /// <summary>
    /// 登录用户的菜单信息 VO；没有子菜单时 children 为 null。
    /// </summary>
    public sealed class MenuVO
    {
        public long Id { get; init; }

        public long ParentId { get; init; }

        public string Name { get; init; } = "";

        public string? Path { get; init; }

        public string? Component { get; init; }

        public string? ComponentName { get; init; }

        public string? Icon { get; init; }

        public bool Visible { get; init; }

        public bool KeepAlive { get; init; }

        public bool AlwaysShow { get; init; }

        public IReadOnlyList<MenuVO>? Children { get; set; }
    }
}

public sealed class AuthSmsSendReqVO
{
    public string? CaptchaVerification { get; set; }

    [NotEmpty("手机号不能为空")]
    [Mobile]
    public string? Mobile { get; set; }

    [NotNull("发送场景不能为空")]
    [InEnum(1, 2, 3, 4, 5, 21, 22, 23)]
    public int? Scene { get; set; }
}

public sealed class AuthSmsLoginReqVO
{
    [NotEmpty("手机号不能为空")]
    [Mobile]
    public string? Mobile { get; set; }

    [NotEmpty("验证码不能为空")]
    public string? Code { get; set; }
}

public sealed class AuthResetPasswordReqVO
{
    [NotEmpty("密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }

    [NotEmpty("手机号不能为空")]
    [Mobile]
    public string? Mobile { get; set; }

    [NotEmpty("手机手机短信验证码不能为空")]
    public string? Code { get; set; }
}
