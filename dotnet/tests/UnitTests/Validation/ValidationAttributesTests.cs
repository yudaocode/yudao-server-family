using Xunit;
using Yudao.Framework.Common.Validation;

namespace Yudao.UnitTests.Validation;

/// <summary>
/// Hibernate Validator 8.0 的 @NotBlank（String#trim）、@Email、@Size（UTF-16 码元）与 @InEnum 文案。
/// </summary>
public class ValidationAttributesTests
{
    [Theory]
    [InlineData(null, false)]
    [InlineData("", false)]
    [InlineData(" \t\n", false)]
    [InlineData("\u0001", false)]
    [InlineData("　", true)]
    [InlineData(" ", true)]
    [InlineData(" a ", true)]
    public void NotBlankTrimsLikeJavaStringTrim(string? value, bool valid)
    {
        Assert.Equal(valid, new NotBlankAttribute("x").IsValid(value));
    }

    [Theory]
    [InlineData(null, true)]
    [InlineData("", true)]
    [InlineData("a@b.com", true)]
    [InlineData("a.b+c@sub.example.cn", true)]
    [InlineData("用户@例子.中国", true)]
    [InlineData("a@[127.0.0.1]", true)]
    [InlineData("a@[IPv6:::1]", true)]
    [InlineData("\"a b\"@example.com", true)]
    [InlineData("a@localhost", true)]
    [InlineData("x", false)]
    [InlineData("a@", false)]
    [InlineData("@b.com", false)]
    [InlineData("a@b.com.", false)]
    [InlineData("a..b@c.com", false)]
    [InlineData("a@-b.com", false)]
    public void EmailFollowsHibernate(string? value, bool valid)
    {
        Assert.Equal(valid, new EmailAttribute("x").IsValid(value));
    }

    [Fact]
    public void EmailLocalPartLimitIs64()
    {
        var email = new EmailAttribute("x");
        Assert.True(email.IsValid(new string('a', 64) + "@b.com"));
        Assert.False(email.IsValid(new string('a', 65) + "@b.com"));
    }

    [Fact]
    public void SizeCountsUtf16CodeUnits()
    {
        var size = new SizeAttribute(0, 2, "x");
        Assert.True(size.IsValid("😀"));
        Assert.False(size.IsValid("😀a"));
        Assert.True(size.IsValid(null));
        Assert.False(size.IsValid(new List<int> { 1, 2, 3 }));
    }

    [Fact]
    public void MinMaxIgnoreNull()
    {
        Assert.True(new MinAttribute(1, "x").IsValid(null));
        Assert.False(new MinAttribute(1, "x").IsValid(0));
        Assert.False(new MaxAttribute(200, "x").IsValid(201));
        Assert.True(new MaxAttribute(200, "x").IsValid(200));
    }
}
