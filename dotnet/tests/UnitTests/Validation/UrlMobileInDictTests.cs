using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using Xunit;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Dict;

namespace Yudao.UnitTests.Validation;

/// <summary>
/// Hibernate @URL（<c>new java.net.URL(spec)</c> 能否解析，期望取自 Go 参照记录的 JDK 实跑结果）、yudao @Mobile 与 @InDict。
/// </summary>
public class UrlMobileInDictTests
{
    [Theory]
    [InlineData("http://a.com", true)]
    [InlineData("http://a.com:80/x", true)]
    [InlineData("http://a.com:x/x", false)]
    [InlineData("http://a.com:/x", true)]
    [InlineData("http://a.com:-1/", true)]
    [InlineData("http://a.com:-2/", false)]
    [InlineData("http://a.com:+80/", true)]
    [InlineData("http://a.com:99999999999/", false)]
    [InlineData("http://a.com:65536/", true)]
    [InlineData("http://u@a.com:8x/", false)]
    [InlineData("http://u@v@a.com:8x/", true)]
    [InlineData("http://[::1]:80/", true)]
    [InlineData("http://[::1/", false)]
    [InlineData("http://[::1]:y/", false)]
    [InlineData("http://a.com:8x?q", false)]
    [InlineData("http://a.com?x:y", true)]
    [InlineData("http://a.com/p:8x", true)]
    [InlineData("http://a.com#:8x", true)]
    [InlineData("http://a.com:8x#f", false)]
    [InlineData("  http://a.com:8x ", false)]
    [InlineData("url:http://a.com", true)]
    [InlineData("URL:http://a.com:8x", false)]
    [InlineData("HTTP://a.com", true)]
    [InlineData("https://a.com:443", true)]
    [InlineData("ftp://a.com:2x", false)]
    [InlineData("file:///tmp/a", true)]
    [InlineData("file://h:9x/a", false)]
    [InlineData("jar:http://a.com!/x", true)]
    [InlineData("jar:http://a.com/x", false)]
    [InlineData("mailto:a@b.com", true)]
    [InlineData("jrt:/java.base", true)]
    [InlineData("http:", true)]
    [InlineData("http:a.com:8x", true)]
    [InlineData("http:/a.com:8x", true)]
    [InlineData("http://", true)]
    [InlineData("http://:80", true)]
    [InlineData("http://a.com:8 0/", false)]
    [InlineData("1http://a.com", false)]
    [InlineData("ht tp://a.com", false)]
    [InlineData("x-y://a", false)]
    [InlineData("data:text/plain,1", false)]
    [InlineData("http://a.com:٨٠/", true)]
    [InlineData("http://a.com:0x50/", false)]
    [InlineData(@"http:\\a.com:8x", true)]
    [InlineData("not a url", false)]
    public void UrlSpecMatchesJavaUrlConstructor(string spec, bool valid)
    {
        Assert.Equal(valid, UrlSpec.CanParse(spec));
    }

    [Theory]
    [InlineData(null, true)]
    [InlineData("", true)]
    [InlineData("x", false)]
    public void UrlAttributePassesNullAndEmpty(string? value, bool valid)
    {
        Assert.Equal(valid, new UrlAttribute("x").IsValid(value));
    }

    [Theory]
    [InlineData(null, true)]
    [InlineData("", true)]
    [InlineData("13800000000", true)]
    [InlineData("+8613800000000", true)]
    [InlineData("008619912345678", true)]
    [InlineData("12345678901", false)]
    [InlineData("14212345678", false)]
    [InlineData("1380000000", false)]
    [InlineData(" ", false)]
    [InlineData("1380000000٠", false)]
    public void MobileFollowsValidationUtils(string? value, bool valid)
    {
        Assert.Equal(valid, new MobileAttribute().IsValid(value));
    }

    [Fact]
    public void InDictComparesIgnoringCaseAndListsValues()
    {
        var attribute = new InDictAttribute("common_status");
        var provider = new SingleServiceProvider(new FakeDictValues());
        ValidationResult? Validate(object? value) =>
            attribute.GetValidationResult(value, new ValidationContext(new object(), provider, null) { MemberName = "Status" });

        Assert.Null(Validate(null));
        Assert.Null(Validate(0));
        Assert.Null(Validate("A"));
        Assert.Equal("必须在指定范围 [0, 1, a]", Validate(3)?.ErrorMessage);
    }

    private sealed class FakeDictValues : IDictDataValueSource
    {
        public IReadOnlyList<string> GetDictDataValueList(string dictType) => dictType == "common_status" ? ["0", "1", "a"] : [];
    }

    private sealed class SingleServiceProvider(IDictDataValueSource source) : IServiceProvider
    {
        public object? GetService(Type serviceType) => serviceType == typeof(IDictDataValueSource) ? source : null;
    }
}
