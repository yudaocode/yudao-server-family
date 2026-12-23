using Xunit;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Auth;

namespace Yudao.UnitTests.SystemSemantics;

/// <summary>登录类请求的校验，约束与文案对照 Java 9be291b8 的 AuthLoginReqVO、AuthSocialLoginReqVO、AuthSmsLoginReqVO、AuthResetPasswordReqVO。</summary>
public sealed class AuthDtoTests
{
    private const string SocialTypes = "必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]";
    private const string Mobile = "15601691300";

    [Theory]
    [InlineData(null, "username: 登录账号不能为空")]
    [InlineData("", "username: 登录账号不能为空, username: 账号长度为 4-30 位, username: 账号格式为数字以及字母")]
    [InlineData("abc", "username: 账号长度为 4-30 位, username: 账号格式为数字以及字母")]
    [InlineData("abcd", null)]
    [InlineData("abcdefghijklmnopqrstuvwxyz0123", null)]
    [InlineData("abcdefghijklmnopqrstuvwxyz01234", "username: 账号长度为 4-30 位, username: 账号格式为数字以及字母")]
    [InlineData("ab_cd", "username: 账号格式为数字以及字母")]
    [InlineData("admin\n", "username: 账号格式为数字以及字母")]
    public void LoginUsername(string? username, string? expected) =>
        Assert.Equal(expected, BeanValidator.Validate(new AuthLoginReqVO { Username = username, Password = "admin123" }));

    [Theory]
    [InlineData(null, "password: 密码不能为空")]
    [InlineData("", "password: 密码不能为空, password: 密码长度为 4-16 位")]
    [InlineData("123", "password: 密码长度为 4-16 位")]
    [InlineData("1234", null)]
    [InlineData("    ", null)]
    [InlineData("1234567890123456", null)]
    [InlineData("12345678901234567", "password: 密码长度为 4-16 位")]
    public void Password(string? password, string? expected)
    {
        Assert.Equal(expected, BeanValidator.Validate(new AuthLoginReqVO { Username = "admin", Password = password }));
        Assert.Equal(expected, BeanValidator.Validate(new AuthResetPasswordReqVO { Password = password, Mobile = Mobile, Code = "1234" }));
    }

    /// <summary>登录时绑定社交账号：带了类型才要求授权码与 state；空白串不算空。captchaVerification 由 Service 按开关判断。</summary>
    [Theory]
    [InlineData(null, null, null, null)]
    [InlineData(20, "code", "state", null)]
    [InlineData(20, " ", " ", null)]
    [InlineData(20, null, "", "socialCodeValid: 授权码不能为空, socialStateValid: 授权 state 不能为空")]
    [InlineData(20, "code", null, "socialStateValid: 授权 state 不能为空")]
    [InlineData(11, "code", "state", "socialType: " + SocialTypes)]
    public void LoginSocialBinding(int? type, string? code, string? state, string? expected) =>
        Assert.Equal(expected, BeanValidator.Validate(new AuthLoginReqVO
        {
            Username = "admin",
            Password = "admin123",
            SocialType = type,
            SocialCode = code,
            SocialState = state,
        }));

    [Theory]
    [InlineData(20, "code", "state", null)]
    [InlineData(null, "", null, "type: 社交平台的类型不能为空, code: 授权码不能为空, state: state 不能为空")]
    [InlineData(0, "code", "state", "type: " + SocialTypes)]
    public void SocialLogin(int? type, string? code, string? state, string? expected) =>
        Assert.Equal(expected, BeanValidator.Validate(new AuthSocialLoginReqVO { Type = type, Code = code, State = state }));

    [Theory]
    [InlineData(Mobile, "1234", null)]
    [InlineData(null, null, "mobile: 手机号不能为空, code: 验证码不能为空")]
    [InlineData("", "1234", "mobile: 手机号不能为空")]
    [InlineData("123", "1234", "mobile: 手机号格式不正确")]
    public void SmsLogin(string? mobile, string? code, string? expected) =>
        Assert.Equal(expected, BeanValidator.Validate(new AuthSmsLoginReqVO { Mobile = mobile, Code = code }));
}
