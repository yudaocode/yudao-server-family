using System.Globalization;
using System.Text;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Sms;

namespace Yudao.UnitTests.Sms;

/// <summary>
/// 短信渠道客户端用到的 JDK 与 Hutool 5.8.48 语义，对照 Java 探针输出（testdata/javamap_probe.tsv，与 Go
/// <c>system/sms/javamap_test.go</c> 的 probeData 同一份，由 HutoolProbe 在 JDK 17 上生成）；用例转写自 Go javamap_test.go 与
/// service_test.go。
/// </summary>
public class SmsJavaSemanticsTests
{
    private static readonly Lazy<string[]> ProbeData = new(() =>
        File.ReadAllLines(Path.Combine(AppContext.BaseDirectory, "Sms", "testdata", "javamap_probe.tsv"), Encoding.UTF8));

    /// <summary>还原探针的转义：<c>\\</c> 为反斜杠，<c>\uXXXX</c>、<c>\UXXXXXXXX</c> 为字符。</summary>
    private static string UnescapeProbe(string text)
    {
        var builder = new StringBuilder();
        for (var i = 0; i < text.Length; i++)
        {
            if (text[i] != '\\' || i + 1 >= text.Length)
            {
                builder.Append(text[i]);
                continue;
            }
            switch (text[i + 1])
            {
                case '\\':
                    builder.Append('\\');
                    i++;
                    break;
                case 'u' or 'U':
                    var width = text[i + 1] == 'U' ? 8 : 4;
                    if (i + 2 + width <= text.Length
                        && uint.TryParse(text.AsSpan(i + 2, width), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out var code))
                    {
                        builder.Append(char.ConvertFromUtf32((int)code));
                        i += 1 + width;
                        continue;
                    }
                    builder.Append('\\');
                    break;
                default:
                    builder.Append('\\');
                    break;
            }
        }
        return builder.ToString();
    }

    private static List<string[]> ProbeLines(string tag) =>
        ProbeData.Value.Select(raw => raw.Split('\t')).Where(parts => parts.Length >= 2 && parts[0] == tag)
            .Select(parts => parts.Skip(1).Select(UnescapeProbe).ToArray()).ToList();

    private static JavaJsonValue Java(string text) => JavaJsonValue.ParseFirst(text);

    /// <summary>LocalDateTime#toString。</summary>
    internal static string JavaLocalDateTime(DateTime value)
    {
        var text = value.ToString("yyyy-MM-dd'T'HH:mm", CultureInfo.InvariantCulture);
        var ticks = value.Ticks % TimeSpan.TicksPerSecond;
        if (value.Second > 0 || ticks > 0)
        {
            text += ":" + value.Second.ToString("00", CultureInfo.InvariantCulture);
            if (ticks > 0)
            {
                var nanos = ticks * 100;
                text += nanos % 1_000_000 == 0 ? "." + (nanos / 1_000_000).ToString("000", CultureInfo.InvariantCulture)
                    : nanos % 1000 == 0 ? "." + (nanos / 1000).ToString("000000", CultureInfo.InvariantCulture)
                    : "." + nanos.ToString("000000000", CultureInfo.InvariantCulture);
            }
        }
        return text;
    }

    private static string Nullable(string? value) => value ?? "<null>";

    private static string ExceptionText(Exception exception) =>
        "EXC " + (exception is JavaException java ? java.JavaClass : exception.Message);

    private static HutoolValue ProbeValue(string valueText) => HutoolValue.Parse("{\"v\":" + valueText + "}", asArray: false).Get("v")!;

    [Fact]
    public void HashMapOrderMatchesJava()
    {
        var lines = ProbeLines("HASHMAP_ORDER");
        Assert.True(lines.Count >= 10, $"探针数据不足：{lines.Count}");
        foreach (var line in lines)
        {
            var keys = line[0].Split(',');
            var parameters = keys.Select((key, i) => new SmsParam(key, Java(i.ToString(CultureInfo.InvariantCulture)))).ToList();
            var got = string.Concat(SmsJava.HashMapEntries(parameters).Select(entry => entry.Key + "=" + entry.Value.ToJavaString() + ","));
            Assert.Equal(line[1], got);
        }
    }

    [Fact]
    public void LinkedMapEntriesKeepFirstPositionLastValue()
    {
        var entries = SmsJava.LinkedMapEntries([new SmsParam("a", Java("1")), new SmsParam("b", Java("2")), new SmsParam("a", Java("3"))]);
        Assert.Equal("a=3,b=2", string.Join(",", entries.Select(entry => entry.Key + "=" + entry.Value.ToJavaString())));
    }

    [Fact]
    public void HutoolJsonWritesLikeJava()
    {
        var lines = ProbeLines("HUTOOL_JSON");
        Assert.Equal(11, lines.Count);
        foreach (var line in lines)
        {
            string got;
            try
            {
                got = HutoolValue.FromJava(Java(line[0])).ToHutoolString(ignoreNull: true);
            }
            catch (JavaException exception)
            {
                got = "EXC " + exception.JavaClass + ": " + exception.Message;
            }
            Assert.True(line[1] == got, $"输入 {line[0]}：\n得到 {got}\nJava {line[1]}");
        }
    }

    private static string ExtractParameters(string body)
    {
        var start = body.IndexOf("\"parameters\":", StringComparison.Ordinal);
        var end = body.LastIndexOf(",\"seq\"", StringComparison.Ordinal);
        if (end < 0)
        {
            end = body.Length - 1;
        }
        return body[start..end];
    }

    /// <summary>七牛 parameters 的写出：Java 探针里键序取自 HashMap，值为 null 的键与数组里的 null 不写。</summary>
    [Fact]
    public void QiniuParametersMatchJava()
    {
        var lines = ProbeLines("QINIU_BODY");
        Assert.Equal(4, lines.Count);
        foreach (var line in lines)
        {
            var parameters = new List<SmsParam>();
            if (line[0] != "<empty>")
            {
                var value = Java(line[0]);
                parameters.AddRange(value.Keys.Select((key, i) => new SmsParam(key, value.Items[i])));
            }
            var body = QiniuSmsClient.SendBody("tpl", "", 1, parameters);
            Assert.Equal(ExtractParameters(line[1]), ExtractParameters(body));
        }
    }

    [Fact]
    public void HutoolGettersMatchJava()
    {
        // Hutool 的字符串转数字另有千分位逗号、指数文本等写法，这里不支持，见 StringToInteger
        var unsupported = new HashSet<string> { "\"1,234\"", "\"1e2\"" };
        foreach (var line in ProbeLines("GETSTR"))
        {
            Assert.True(line[1] == Nullable(ProbeValue(line[0]).Str()), $"getStr({line[0]})，Java {line[1]}");
        }
        foreach (var line in ProbeLines("GETBOOL"))
        {
            var b = ProbeValue(line[0]).Boolean();
            var got = b is null ? "<null>" : b.Value ? "true" : "false";
            Assert.True(line[1] == got, $"getBool({line[0]}) = {got}，Java {line[1]}");
        }
        foreach (var line in ProbeLines("GETINT").Where(line => !unsupported.Contains(line[0])))
        {
            var got = ProbeValue(line[0]).Integer()?.ToString(CultureInfo.InvariantCulture) ?? "<null>";
            Assert.True(line[1] == got, $"getInt({line[0]}) = {got}，Java {line[1]}");
        }
        foreach (var line in ProbeLines("GETLONG").Where(line => !unsupported.Contains(line[0])))
        {
            var got = ProbeValue(line[0]).Long()?.ToString(CultureInfo.InvariantCulture) ?? "<null>";
            Assert.True(line[1] == got, $"getLong({line[0]}) = {got}，Java {line[1]}");
        }
    }

    [Fact]
    public void HutoolLocalDateTimeMatchesJava()
    {
        var shanghai = TimeZoneInfo.FindSystemTimeZoneById("Asia/Shanghai");
        var now = new DateTime(2026, 12, 5, 12, 0, 0, DateTimeKind.Unspecified);
        // RFC 2822 写法与公元前后的儒略历换算没有实现；HH:mm:ss 取当天，单独测
        var unsupported = new HashSet<string> { "\"Fri Dec 05 04:05:06 CST 2026\"", "\"0000-00-00 00:00:00\"", "\"04:05:06\"" };
        var lines = ProbeLines("GETLDT");
        Assert.True(lines.Count >= 40, $"探针数据行数 {lines.Count}");
        foreach (var line in lines.Where(line => !unsupported.Contains(line[0])))
        {
            var result = ProbeValue(line[0]).LocalDateTime(shanghai, now);
            var got = result is { } value ? JavaLocalDateTime(value) : "null";
            Assert.True(line[1] == got, $"getLocalDateTime({line[0]}) = {got}，Java {line[1]}");
        }
        // HH:mm:ss 取当天（Java 探针当时为 2026-12-06，与运行日期有关，这里固定 now）
        Assert.Equal("2026-12-05T04:05:06", JavaLocalDateTime(ProbeValue("\"04:05:06\"").LocalDateTime(shanghai, now)!.Value));
        // 毫秒时间戳落在指定时区
        Assert.Equal("2025-12-05T04:05:06", JavaLocalDateTime(ProbeValue("1764907506000").LocalDateTime(TimeZoneInfo.Utc, now)!.Value));
    }

    [Fact]
    public void HutoolNumbersAndNestedValuesMatchJava()
    {
        var numbers = ProbeLines("NUM");
        Assert.Equal(25, numbers.Count);
        foreach (var line in numbers)
        {
            var value = ProbeValue(line[0]);
            Assert.True(line[1] == Nullable(value.Str()), $"getStr({line[0]}) = {value.Str()}，Java {line[1]}");
            var wantKind = line[2] switch
            {
                "Integer" or "Long" => HutoolKind.Int,
                "String" => HutoolKind.String,
                _ => HutoolKind.Decimal,
            };
            Assert.True(wantKind == value.Kind, $"{line[0]} 的类型 {value.Kind}，Java {line[2]}");
            Assert.Equal(line[3], HutoolValue.Parse("{\"v\":" + line[0] + "}", asArray: false).ToHutoolString(ignoreNull: false));
        }
        var nested = ProbeLines("NESTED");
        Assert.Equal(5, nested.Count);
        foreach (var line in nested)
        {
            Assert.Equal(line[1], Nullable(HutoolValue.Parse(line[0], asArray: false).Get("v")!.Str()));
        }
        var dup = ProbeLines("DUP")[0];
        Assert.Equal(dup[1], HutoolValue.Parse("{\"a\":1,\"b\":2,\"a\":3}", asArray: false).ToHutoolString(ignoreNull: false));
    }

    [Fact]
    public void HutoolParseObjectAndArrayMatchJava()
    {
        // Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律解析失败，不在比对范围内
        var lenient = new HashSet<string> { "{'a':'b'}", "{a:1}", "{\"a\":1,}", "<a>1</a>", "<html></html>", "{\"a\":NaN}", "{\"a\":01}" };
        foreach (var line in ProbeLines("ODD_OBJ").Where(line => !lenient.Contains(line[0])))
        {
            if (line[1].StartsWith("EXC ", StringComparison.Ordinal))
            {
                Assert.Throws<JavaException>(() => HutoolValue.Parse(line[0], asArray: false));
                continue;
            }
            Assert.Equal(line[1], HutoolValue.Parse(line[0], asArray: false).ToHutoolString(ignoreNull: false));
        }
        foreach (var line in ProbeLines("ODD_ARR"))
        {
            if (line[1].StartsWith("EXC ", StringComparison.Ordinal))
            {
                Assert.Throws<JavaException>(() => HutoolValue.Parse(line[0], asArray: true));
                continue;
            }
            HutoolValue array;
            try
            {
                array = HutoolValue.Parse(line[0], asArray: true);
            }
            catch (JavaException) when (line[0] == "[{\"a\":1},]")
            {
                continue; // Hutool 容忍尾逗号
            }
            var classes = string.Concat(array.Items.Select(item => item.Kind switch
            {
                HutoolKind.Int => "Integer",
                HutoolKind.Object => "JSONObject",
                HutoolKind.Array => "JSONArray",
                _ => "",
            } + ","));
            Assert.Equal(line[1], array.ToHutoolString(ignoreNull: true) + " " + classes);
        }
        void Check(string tag, Func<HutoolValue, HutoolValue?> pick, bool ignoreNull)
        {
            foreach (var line in ProbeLines(tag))
            {
                var root = HutoolValue.Parse(line[0], asArray: false);
                string got;
                try
                {
                    got = pick(root)?.ToHutoolString(ignoreNull) ?? "null";
                }
                catch (JavaException exception)
                {
                    got = ExceptionText(exception);
                }
                var want = line[1].Split(':', 2)[0];
                Assert.True(got == want || got == line[1], $"{tag}({line[0]}) = {got}，Java {line[1]}");
            }
        }
        Check("GETJSONARRAY", root => root.ArrayOf("items"), ignoreNull: true);
        Check("GETJSONOBJECT", root => root.ObjectOf("v"), ignoreNull: false);
        Check("ARRAY0", root => root.ArrayOf("v") is { } array ? array.ObjectAt(0) : throw new InvalidOperationException("v 为 null"), ignoreNull: false);
    }

    [Fact]
    public void JavaIntegerParsingMatchesJava()
    {
        void Check(string tag, int bits)
        {
            var lines = ProbeLines(tag);
            Assert.Equal(17, lines.Count);
            foreach (var line in lines)
            {
                string got;
                try
                {
                    got = "OK " + SmsJava.ParseInteger(line[0], bits).ToString(CultureInfo.InvariantCulture);
                }
                catch (JavaException exception)
                {
                    got = "EXC java.lang." + exception.JavaClass + ": " + exception.Message;
                }
                Assert.True(line[1] == got, $"{tag}({line[0]}) = {got}，Java {line[1]}");
            }
        }
        Check("INTEGER_VALUEOF", 32);
        Check("LONG_VALUEOF", 64);
        foreach (var tag in new[] { "INTEGER_VALUEOF_NULL", "LONG_VALUEOF_NULL" })
        {
            var exception = Assert.Throws<JavaException>(() => SmsJava.ParseInteger(null, 32));
            Assert.Equal(ProbeLines(tag)[0][1], "EXC java.lang." + exception.JavaClass + ": " + exception.Message);
        }
    }

    [Fact]
    public void JavaSplitAndTrimMatchJava()
    {
        foreach (var line in ProbeLines("SPLIT_TRIM"))
        {
            Assert.Equal(line[1], SmsJava.SplitSpaceLength(SmsClients.JavaTrim(line[0])).ToString(CultureInfo.InvariantCulture));
        }
        foreach (var line in ProbeLines("SPLIT_RAW"))
        {
            Assert.Equal(line[1], SmsJava.SplitSpaceLength(line[0]).ToString(CultureInfo.InvariantCulture));
        }
    }

    [Theory]
    [InlineData("id app", "id", "app")]
    [InlineData(" id app", " id", "app")]
    [InlineData("id app ", "id app", "")]
    [InlineData("id  app", "id ", "app")]
    [InlineData("id", "id", "")]
    [InlineData("", "", "")]
    [InlineData(" id", "", "id")]
    public void SubBeforeAfterLastSpace(string input, string before, string after)
    {
        Assert.Equal(before, SmsJava.SubBeforeLastSpace(input));
        Assert.Equal(after, SmsJava.SubAfterLastSpace(input));
    }

    [Fact]
    public void HutoolDecodeParamMapMatchesJava()
    {
        // 键里带 `=` 的用例（百分号编码的等号）与按 `=` 拆分期望值冲突，单独断言
        foreach (var line in ProbeLines("DECODE").Where(line => line[0] is not ("a%3D1=2" or "a=1&amp;amp;b=2")))
        {
            var want = new Dictionary<string, string?>();
            foreach (var pair in line[1].Split(';').Where(pair => pair.Length > 0))
            {
                var at = pair.IndexOf('=', StringComparison.Ordinal);
                var (key, value) = at < 0 ? (pair, "") : (pair[..at], pair[(at + 1)..]);
                want[key] = value == "<null>" ? null : value;
            }
            var got = SmsJava.DecodeParamMap(line[0]);
            Assert.True(want.Count == got.Count, $"{line[0]}：得到 {got.Count} 个参数，Java {want.Count} 个（{line[1]}）");
            foreach (var (key, value) in want)
            {
                Assert.True(got.TryGetValue(key, out var actual) && actual == value, $"{line[0]} 的参数 {key}，Java {value}");
            }
        }
        Assert.Equal("2", SmsJava.DecodeParamMap("a%3D1=2")["a=1"]);
        // `&amp;` 只吃掉一层：键 "amp;b" 的值为 2
        var amp = SmsJava.DecodeParamMap("a=1&amp;amp;b=2");
        Assert.Equal("1", amp["a"]);
        Assert.Equal("2", amp["amp;b"]);
    }

    /// <summary>
    /// DECODEN：参数个数与逐个键值，没有 DECODE 的歧义。华为云回调的分隔符只有 <c>&amp;</c>（以及小写的 <c>&amp;amp;</c>），
    /// <c>;</c>、<c>%26</c>、<c>&amp;AMP;</c> 都不分隔，空白原样保留。
    /// </summary>
    [Fact]
    public void HutoolDecodeParamMapStrictMatchesJava()
    {
        var lines = ProbeLines("DECODEN");
        Assert.True(lines.Count >= 23, $"探针行数 {lines.Count}");
        foreach (var line in lines)
        {
            var got = SmsJava.DecodeParamMap(line[0]);
            Assert.True(line[1] == got.Count.ToString(CultureInfo.InvariantCulture), $"{line[0]}：得到 {got.Count} 个参数，Java {line[1]} 个");
            for (var i = 2; i + 1 < line.Length; i += 2)
            {
                var want = line[i + 1] == "<null>" ? null : line[i + 1];
                Assert.True(got.TryGetValue(line[i], out var actual) && actual == want, $"{line[0]} 的参数 {line[i]} = {actual}，Java {want}");
            }
        }
    }

    [Fact]
    public void JavaInstantParseMatchesJava()
    {
        var lines = ProbeLines("INSTANT");
        Assert.True(lines.Count >= 20, $"探针行数 {lines.Count}");
        foreach (var line in lines)
        {
            if (line[0] == "<null>")
            {
                var exception = Assert.Throws<JavaException>(() => SmsJava.ParseInstantUtc(null));
                Assert.Equal("NullPointerException", exception.JavaClass);
                Assert.Equal("text", exception.Message);
                continue;
            }
            if (line[1].StartsWith("EXC ", StringComparison.Ordinal))
            {
                var exception = Assert.Throws<JavaException>(() => SmsJava.ParseInstantUtc(line[0]));
                var wantClass = line[1]["EXC ".Length..].Split(':', 2)[0].Replace("java.time.format.", "", StringComparison.Ordinal)
                    .Replace("java.time.", "", StringComparison.Ordinal);
                Assert.True(wantClass == exception.JavaClass, $"Instant.parse({line[0]}) 异常类 {exception.JavaClass}，Java {wantClass}");
                continue;
            }
            if (line[1].StartsWith("OK +", StringComparison.Ordinal) || line[1].StartsWith("OK -", StringComparison.Ordinal))
            {
                // 年份超出 DateTime 范围（1～9999，MySQL datetime 同样存不下）：.NET 报 DateTimeException，见 dotnet/AGENTS.md 第 13 节
                var exception = Assert.Throws<JavaException>(() => SmsJava.ParseInstantUtc(line[0]));
                Assert.Equal("DateTimeException", exception.JavaClass);
                continue;
            }
            Assert.Equal(TruncateTo100Ns(line[1]), "OK " + JavaLocalDateTime(SmsJava.ParseInstantUtc(line[0])));
        }
    }

    /// <summary>.NET 的 DateTime 精度为 100 纳秒：Java 输出的 9 位纳秒截到 7 位后，按 LocalDateTime.toString 的 3/6/9 位分组重新输出。</summary>
    private static string TruncateTo100Ns(string javaText)
    {
        var dot = javaText.LastIndexOf('.');
        if (dot < 0 || javaText.Length - dot - 1 != 9)
        {
            return javaText;
        }
        var fraction = javaText[(dot + 1)..(dot + 8)] + "00";
        while (fraction.Length > 0 && fraction.EndsWith("000", StringComparison.Ordinal))
        {
            fraction = fraction[..^3];
        }
        return javaText[..dot] + (fraction.Length == 0 ? "" : "." + fraction);
    }

    [Fact]
    public void HutoolQuoteEscapes()
    {
        // 与 HutoolProbe 的 HUTOOL_JSON 用例一致：边界字符是否转义
        var got = HutoolValue.QuoteString("a/\u007f\u0080\u00a0\u00a1\u2010\u2011\u2027\u2028\u202f\u2030\u2066\u206f\u2070\u0001\"\\\U0001f600");
        var want = "\"a/" + "\u007f" + "\\u0080\\u00a0" + "\u00a1" + "\\u2010" + "\u2011\u2027" + "\\u2028\\u202f" + "\u2030" + "\\u2066\\u206f"
                   + "\u2070" + "\\u0001\\\"\\\\" + "\U0001f600" + "\"";
        Assert.Equal(want, got);
        Assert.Equal("\"\"", HutoolValue.QuoteString(""));
    }

    [Theory]
    [InlineData("1.0", "1.0", "1")]
    [InlineData("1e2", "1E+2", "100")]
    [InlineData("-1.50e+3", "-1.50E+3", "-1500")]
    [InlineData("0.0000001", "1E-7", "0.0000001")]
    [InlineData("0.000001", "0.000001", "0.000001")]
    [InlineData("0e5", "0E+5", "0")]
    [InlineData("12345678.9", "12345678.9", "12345678.9")]
    [InlineData("-0.0", "0.0", "0")]
    public void BigDecimalText(string input, string javaString, string plain)
    {
        Assert.True(BigDec.TryParse(input, out var value));
        Assert.Equal(javaString, value.JavaString());
        Assert.Equal(plain, value.StrippedPlain());
    }

    // ---------- 发送与日志（转写自 Go service_test.go） ----------

    [Fact]
    public void BuildTemplateParams()
    {
        static SmsTemplateDO Template(string parameters) => new() { Id = 7, Code = "c", Params = parameters };
        // 按模板的参数名顺序取值，重复的参数名重复出现
        var got = SmsTemplateParams.Build(Template("[\"b\",\"a\",\"b\"]"), Java("{\"a\":1,\"b\":\"x\",\"c\":null}"));
        Assert.Equal("b=x a=1 b=x", string.Join(" ", got.Select(item => item.Key + "=" + item.Value.ToJavaString())));
        // 值为 null 或缺键：1_002_013_001
        foreach (var input in new[] { "{\"a\":1}", "{\"a\":1,\"b\":null}" })
        {
            var exception = Assert.Throws<ServiceException>(() => SmsTemplateParams.Build(Template("[\"a\",\"b\"]"), Java(input)));
            Assert.Equal(1_002_013_001, exception.Code);
            Assert.Equal("模板参数(b)缺失", exception.Message);
        }
        // templateParams 为 null：模板没有参数时照常，有参数时系统异常（Java 空指针）
        Assert.Empty(SmsTemplateParams.Build(Template("[]"), null));
        Assert.Throws<InvalidOperationException>(() => SmsTemplateParams.Build(Template("[\"a\"]"), null));
    }

    [Fact]
    public void RootCauseMessage()
    {
        Assert.Equal("IllegalArgumentException: 格式不正确", SmsJava.RootCauseMessage(JavaException.IllegalArgument("格式不正确")));
        Assert.Equal("连接短信渠道失败", SmsJava.RootCauseMessage(new SmsChannelException("连接短信渠道失败")));
        // 其它异常只给类型名，不带可能含请求参数的消息
        Assert.Equal("InvalidOperationException", SmsJava.RootCauseMessage(new InvalidOperationException("含 SECRET 的消息")));
    }

    /// <summary>认证验证码模板的日志读出时遮蔽：参数与正文里的验证码都换成 ******；其它模板原样；没有 code 参数时不变。</summary>
    [Fact]
    public void MaskStoredCode()
    {
        var parameters = Java("{\"code\":\"123456\",\"x\":1}");
        var (masked, content) = SmsTemplateParams.MaskStoredCode("admin-sms-login", parameters, "您的验证码是123456，123456 十分钟内有效");
        Assert.Equal("{\"code\":\"******\",\"x\":1}", masked!.ToJson());
        Assert.Equal("您的验证码是******，****** 十分钟内有效", content);
        Assert.Equal("{\"code\":\"123456\",\"x\":1}", parameters.ToJson());
        // 历史数据里的数字验证码
        (masked, content) = SmsTemplateParams.MaskStoredCode("user-reset-password", Java("{\"code\":9999}"), "验证码9999");
        Assert.Equal("{\"code\":\"******\"}", masked!.ToJson());
        Assert.Equal("验证码******", content);
        foreach (var (template, text) in new[] { ("e2e-notice", "{\"code\":\"123456\"}"), ("admin-sms-login", "{\"name\":\"a\"}"), ("admin-sms-login", "null") })
        {
            var value = Java(text);
            (masked, content) = SmsTemplateParams.MaskStoredCode(template, value, "正文123456");
            Assert.Equal(value.ToJson(), masked!.ToJson());
            Assert.Equal("正文123456", content);
        }
        (masked, content) = SmsTemplateParams.MaskStoredCode("admin-sms-login", null, "正文123456");
        Assert.Null(masked);
        Assert.Equal("正文123456", content);
    }

    /// <summary>验证码范围：0 ≤ begin ≤ end ≤ 999999（code 列宽 6）。</summary>
    [Theory]
    [InlineData(100000, 999999, true)]
    [InlineData(0, 0, true)]
    [InlineData(9999, 9999, true)]
    [InlineData(0, SmsCodeOptions.MaxEndCode, true)]
    [InlineData(5, 4, false)]
    [InlineData(-1, 5, false)]
    [InlineData(0, SmsCodeOptions.MaxEndCode + 1, false)]
    public void CodeOptionsValidate(int begin, int end, bool ok)
    {
        var options = new SmsCodeOptions { BeginCode = begin, EndCode = end };
        if (ok)
        {
            options.Validate();
        }
        else
        {
            Assert.Throws<InvalidOperationException>(options.Validate);
        }
    }

    /// <summary>回执字段的字符串化与输入同量级：超长指数的小数按 BigDecimal#toString 写科学计数法，不展开。</summary>
    [Fact]
    public void ReceiptFieldStringIsBounded()
    {
        var items = SmsTransport.ParseItemArray("[{\"err_code\":1e999999,\"err_msg\":-1.5E-999999,\"biz_id\":{\"a\":[1,2]}}]");
        foreach (var key in new[] { "err_code", "err_msg", "biz_id" })
        {
            var text = items[0].StrOf(key);
            Assert.NotNull(text);
            Assert.True(text.Length <= 32, $"{key}: {text}");
        }
    }

    /// <summary>后台发送抛异常时记录后结束，不拖垮进程；之后的发送照常执行，停止时等待进行中的发送。</summary>
    [Fact]
    public async Task SendQueueSurvivesFailures()
    {
        var queue = new SmsSendQueue(Microsoft.Extensions.Logging.Abstractions.NullLogger<SmsSendQueue>.Instance);
        queue.Run(1, () => throw new InvalidOperationException("模拟渠道客户端故障"));
        queue.Run(2, () => Task.FromException(new FormatException("模拟异步故障")));
        Assert.True(await queue.WaitAsync(TestContext.Current.CancellationToken));
        var done = false;
        queue.Run(3, async () =>
        {
            await Task.Delay(50, TestContext.Current.CancellationToken);
            done = true;
        });
        await queue.StopAsync(TestContext.Current.CancellationToken);
        Assert.True(done);
        // 停止超时：不再等待
        using var release = new SemaphoreSlim(0);
        queue.Run(4, () => release.WaitAsync(TestContext.Current.CancellationToken));
        using var timeout = new CancellationTokenSource(TimeSpan.FromMilliseconds(50));
        Assert.False(await queue.WaitAsync(timeout.Token));
        release.Release();
    }
}
