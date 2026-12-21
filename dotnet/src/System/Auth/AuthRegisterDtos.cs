using Yudao.Framework.Common.Validation;

namespace Yudao.Module.System.Auth;

/// <summary>
/// 管理后台 - 注册 Request VO。校验特性与文案取自 Java AuthRegisterReqVO（含父类 CaptchaVerificationReqVO；captchaVerification 只在开启
/// 验证码时按 CodeEnableGroup 校验，由 Service 判断）。同一字段的多个特性按共用 E2E 期望的报错先后排列（空白、长度、格式）。
/// </summary>
public sealed class AuthRegisterReqVO
{
    public string? CaptchaVerification { get; set; }

    [NotBlank("用户账号不能为空")]
    [Size(4, 30, "用户账号长度为 4-30 个字符")]
    [Pattern("^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成")]
    public string? Username { get; set; }

    [NotBlank("用户昵称不能为空")]
    [Size(0, 30, "用户昵称长度不能超过 30 个字符")]
    public string? Nickname { get; set; }

    [NotEmpty("密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }
}

/// <summary>管理后台 - 手机确认扫码登录 Request VO（Java AuthQrcodeConfirmReqVO）。</summary>
public sealed class AuthQrcodeConfirmReqVO
{
    [NotEmpty("二维码编号不能为空")]
    [Pattern("[a-f0-9]{32}", "二维码编号格式不正确")]
    public string? QrcodeId { get; set; }
}

/// <summary>管理后台 - 电脑轮询扫码登录 Request VO（Java AuthQrcodePollReqVO，继承确认请求的 qrcodeId）。</summary>
public sealed class AuthQrcodePollReqVO
{
    [NotEmpty("二维码编号不能为空")]
    [Pattern("[a-f0-9]{32}", "二维码编号格式不正确")]
    public string? QrcodeId { get; set; }

    [NotEmpty("领取凭证不能为空")]
    [Pattern("[a-f0-9]{32}", "领取凭证格式不正确")]
    public string? Secret { get; set; }
}

/// <summary>管理后台 - 扫码登录二维码 Response VO。</summary>
public sealed class AuthQrcodeCreateRespVO
{
    public required string QrcodeId { get; init; }

    public required string Secret { get; init; }

    public required string QrContent { get; init; }

    public int ExpiresIn { get; init; }
}

/// <summary>管理后台 - 扫码登录结果 Response VO：login 只在确认后领取成功时有值。</summary>
public sealed class AuthQrcodePollRespVO
{
    public int Status { get; init; }

    public AuthLoginRespVO? Login { get; init; }
}
