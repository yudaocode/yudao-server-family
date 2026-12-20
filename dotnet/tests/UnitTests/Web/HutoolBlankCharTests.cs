using Xunit;
using Yudao.Framework.Common.Util;

namespace Yudao.UnitTests.Web;

/// <summary>Hutool 5.8.48 StrUtil.isBlank 认定的空白字符，用例与 Go <c>framework/hutool/hutool_test.go</c> 相同（Java 实跑）。</summary>
public class HutoolBlankCharTests
{
    [Theory]
    [InlineData("\u200b", false)]
    [InlineData("\u200c", true)]
    [InlineData("\u0085", false)]
    [InlineData("\u001c", true)]
    [InlineData("\u2028", true)]
    [InlineData("\u3164", true)]
    [InlineData("\u2800", true)]
    [InlineData("\u180e", true)]
    [InlineData("\u202a", true)]
    [InlineData("\u0000", true)]
    [InlineData("\ufeff\u3000 ", true)]
    [InlineData(" a ", false)]
    [InlineData("\u00a0x", false)]
    public void IsBlankMatchesHutool(string text, bool blank) => Assert.Equal(blank, StringUtils.IsBlank(text));
}
