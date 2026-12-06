using Xunit;
using Yudao.Framework.Captcha;

namespace Yudao.UnitTests.Captcha;

public class CaptchaCodecTests
{
    // 与前端 CryptoJS.AES.encrypt(Utf8.parse(word), Utf8.parse(key), {mode: ECB, padding: Pkcs7}) 互通；
    // 期望值由 `openssl enc -aes-128-ecb -K <key 的十六进制> -base64 -A` 生成。
    [Fact]
    public void AesKnownVectorAndRoundTrip()
    {
        const string key = "XwKsGlMcdPMEhR1B";
        const string plain = """{"x":162.75,"y":5}""";
        string encrypted = CaptchaCodec.Encrypt(plain, key);
        Assert.Equal("JORiJL+z3zPKQqIsVPCGk7R+bWLhkoNHetrLSvQPj1A=", encrypted);
        Assert.True(CaptchaCodec.TryDecrypt(encrypted, key, out string decrypted));
        Assert.Equal(plain, decrypted);
        Assert.Equal("abc", CaptchaCodec.Encrypt("abc", " "));
        Assert.False(CaptchaCodec.TryDecrypt(string.Empty, key, out _));
        Assert.Throws<CaptchaCryptoException>(() => CaptchaCodec.TryDecrypt("!!!", key, out _));
        Assert.Equal(16, CaptchaCodec.GenerateKey().Length);
    }

    [Fact]
    public void AesRejectsBadKeyAndCiphertext()
    {
        CaptchaCryptoException keyError = Assert.Throws<CaptchaCryptoException>(() => CaptchaCodec.Encrypt("x", "short"));
        Assert.Equal("Invalid AES key length: 5 bytes", keyError.Message);
        Assert.Throws<CaptchaCryptoException>(() => CaptchaCodec.TryDecrypt("AAAA", "XwKsGlMcdPMEhR1B", out _));
        // 错误的密钥解出来通常填充不合法
        string encrypted = CaptchaCodec.Encrypt("""{"x":1,"y":2}""", "XwKsGlMcdPMEhR1B");
        try
        {
            Assert.True(CaptchaCodec.TryDecrypt(encrypted, "AAAAAAAAAAAAAAAA", out string wrong));
            Assert.NotEqual("""{"x":1,"y":2}""", wrong);
        }
        catch (CaptchaCryptoException)
        {
            // 填充校验失败，符合预期
        }
    }

    [Fact]
    public void GenerateKeyUsesAlphanumericOnly()
    {
        for (int i = 0; i < 50; i++)
        {
            Assert.Matches("^[A-Za-z0-9]{16}$", CaptchaCodec.GenerateKey());
        }
    }

    [Theory]
    [InlineData("""{"secretKey":"abc","x":230,"y":5}""", 230, 5, "abc", true)]
    [InlineData("""{"x":162.75,"y":5}""", 162, 5, "", true)]
    [InlineData("""{"x":-0.9,"y":5.0}""", 0, 5, "", true)]
    [InlineData("""{"y":5}""", 0, 5, "", true)]
    [InlineData("""{"x":1e300,"y":5}""", int.MaxValue, 5, "", true)]
    [InlineData("""{"x":-1e999,"y":5}""", int.MinValue, 5, "", true)]
    [InlineData("""{"x":NaN,"y":5}""", 0, 5, "", true)]
    [InlineData("""{"x"}""", 0, 0, "", false)]
    [InlineData("""{"x":"a"}""", 0, 0, "", false)]
    public void ParsePointLikeJava(string text, int x, int y, string key, bool ok)
    {
        bool parsed = CaptchaCodec.TryParsePoint(text, out CaptchaPoint point);
        Assert.Equal(ok, parsed);
        if (ok)
        {
            Assert.Equal(new CaptchaPoint(key, x, y), point);
        }
    }

    [Fact]
    public void ParsePointsAndJson()
    {
        List<CaptchaOptionalPoint> points = CaptchaCodec.ParsePoints("""[{"x":10,"y":20},{"x":30,"y":40},{"x":50,"y":60}]""");
        Assert.Equal(3, points.Count);
        Assert.Equal(30, points[1].Point.X);
        Assert.Equal(60, points[2].Point.Y);
        Assert.All(points, p => Assert.True(p.Ok));
        Assert.Equal("""{"secretKey":"k","x":1,"y":-2}""", new CaptchaPoint("k", 1, -2).ToJson());
    }

    [Fact]
    public void JavaSplitDropsTrailingEmptyStrings()
    {
        Assert.Equal(["a", "b"], CaptchaCodec.JavaSplit("a,b,,", ","));
        Assert.Equal([string.Empty], CaptchaCodec.JavaSplit(string.Empty, ","));
        Assert.Empty(CaptchaCodec.JavaSplit(",,", ","));
    }

    [Theory]
    [InlineData("12", 12)]
    [InlineData(" 7.9f ", 7)]
    [InlineData("-7.9d", -7)]
    [InlineData("Infinity", int.MaxValue)]
    [InlineData("-Infinity", int.MinValue)]
    [InlineData("1e10", int.MaxValue)]
    public void JavaDoubleIntSaturates(string text, int expected)
    {
        Assert.True(CaptchaCodec.TryJavaDoubleInt(text, out int actual));
        Assert.Equal(expected, actual);
    }

    [Theory]
    [InlineData("")]
    [InlineData("abc")]
    [InlineData("1,2")]
    [InlineData("0x10")]
    public void JavaDoubleIntRejectsGarbage(string text)
    {
        Assert.False(CaptchaCodec.TryJavaDoubleInt(text, out _));
    }

    [Fact]
    public void TypeParseAndJavaNames()
    {
        Assert.True(CaptchaTypes.TryParse("blockPuzzle", out CaptchaType a));
        Assert.Equal(CaptchaType.BlockPuzzle, a);
        Assert.True(CaptchaTypes.TryParse("clickWord", out CaptchaType b));
        Assert.Equal(CaptchaType.ClickWord, b);
        Assert.True(CaptchaTypes.TryParse("pictureWord", out CaptchaType c));
        Assert.Equal(CaptchaType.PictureWord, c);
        Assert.False(CaptchaTypes.TryParse("blockPuzzle,clickWord", out _));
        Assert.False(CaptchaTypes.TryParse("BlockPuzzle", out _));
        Assert.False(CaptchaTypes.TryParse(null, out _));
        Assert.False(CaptchaTypes.TryParse(string.Empty, out _));
        foreach (CaptchaType type in Enum.GetValues<CaptchaType>())
        {
            Assert.True(CaptchaTypes.TryParse(CaptchaTypes.ToJavaName(type), out CaptchaType round));
            Assert.Equal(type, round);
        }
    }
}
