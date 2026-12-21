using Xunit;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.User;

namespace Yudao.UnitTests.Excel;

/// <summary>对应 Java <c>ValidationUtils#validate</c> 的 <c>ConstraintViolationException#getMessage</c>：「属性: 文案」，多条用 <c>, </c> 连接。</summary>
public class BeanValidatorTests
{
    [Fact]
    public void ValidObjectHasNoViolation()
    {
        var request = new UserSaveReqVO { Username = "yunai", Nickname = "芋道", Mobile = "15601691300", Email = "a@b.cn", Password = "123456" };
        Assert.Null(BeanValidator.Validate(request));
    }

    [Fact]
    public void MissingUsernameReportsTheNotBlankMessage()
    {
        var request = new UserSaveReqVO { Nickname = "n", Password = "123456" };
        Assert.Equal("username: 用户账号不能为空", BeanValidator.Validate(request));
    }

    [Fact]
    public void InvalidMobileReportsTheMobileMessage()
    {
        var request = new UserSaveReqVO { Username = "yunai", Mobile = "123", Password = "123456" };
        Assert.Equal("mobile: 手机号格式不正确", BeanValidator.Validate(request));
    }

    [Fact]
    public void AllViolationsAreCollectedInPropertyDeclarationOrderEvenWhenAPropertyFails()
    {
        // 用户名短且含非法字符：Pattern 与 Size 两条；手机号非法一条；密码为空：Length 一条，新增（无 id）时又触发 passwordValid
        var request = new UserSaveReqVO { Username = "a b", Mobile = "123", Password = "" };
        Assert.Equal(
            "username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, mobile: 手机号格式不正确, "
            + "password: 密码长度为 4-16 位, passwordValid: 密码不能为空",
            BeanValidator.Validate(request));
    }
}
