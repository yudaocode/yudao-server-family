using Xunit;
using Yudao.Server;

namespace Yudao.UnitTests.Sms;

/// <summary>验证码范围的环境变量 YUDAO_SMS_CODE_BEGIN / YUDAO_SMS_CODE_END。</summary>
public sealed class SmsCodeConfigTests
{
    private static Func<string, string?> Env(string? begin, string? end) => name => name switch
    {
        "YUDAO_SMS_CODE_BEGIN" => begin,
        "YUDAO_SMS_CODE_END" => end,
        _ => null,
    };

    [Theory]
    [InlineData(null, null, 100000, 999999)]
    [InlineData("", "", 100000, 999999)]
    [InlineData("9999", "9999", 9999, 9999)]
    [InlineData("0", "0", 0, 0)]
    [InlineData("000123", null, 123, 999999)]
    public void ParsesRange(string? begin, string? end, int wantBegin, int wantEnd)
    {
        var options = ServerConfig.ParseSmsCode(Env(begin, end));
        Assert.Equal((wantBegin, wantEnd), (options.BeginCode, options.EndCode));
        // 其余参数保持 Java 默认值
        Assert.Equal((10, 5), (options.SendMaximumPerDay, options.ValidateMaximumQuantity));
    }

    [Theory]
    [InlineData("abc", null, "YUDAO_SMS_CODE_BEGIN 必须是非负整数")]
    [InlineData("-1", null, "YUDAO_SMS_CODE_BEGIN 必须是非负整数")]
    [InlineData(" 1", null, "YUDAO_SMS_CODE_BEGIN 必须是非负整数")]
    [InlineData(null, "1e3", "YUDAO_SMS_CODE_END 必须是非负整数")]
    [InlineData(null, "99999999999", "YUDAO_SMS_CODE_END 必须是非负整数")]
    [InlineData("2", "1", "YUDAO_SMS_CODE_BEGIN / YUDAO_SMS_CODE_END：验证码范围的起始值不能大于结束值")]
    [InlineData(null, "1000000", "YUDAO_SMS_CODE_BEGIN / YUDAO_SMS_CODE_END：验证码范围的结束值不能超过 999999（验证码列宽 6）")]
    public void RejectsInvalidRange(string? begin, string? end, string message)
    {
        var exception = Assert.Throws<InvalidOperationException>(() => ServerConfig.ParseSmsCode(Env(begin, end)));
        Assert.Equal(message, exception.Message);
    }
}
