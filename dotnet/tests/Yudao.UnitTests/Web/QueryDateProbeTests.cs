using System.Text.Json;
using Microsoft.AspNetCore.WebUtilities;
using Xunit;
using Yudao.Framework.Common;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象的 <c>LocalDate</c>（不带注解）、<c>LocalDate[]</c>（<c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c>）与
/// <c>LocalDateTime</c>（不带注解）逐条对照 Java 实跑：Java 基线 9be291b8 的 Spring 6.2 MockMvc 结果，与 nodejs
/// <c>src/framework/web/testdata</c> 同一份（<c>date-query-java-probe.tsv</c> 的 EQ、BETWEEN 行，<c>datetime-query-java-probe.tsv</c>），
/// 只取不带 Accept-Language 的行。查询串按 Servlet 解码后按 <see cref="QueryObjectBinder"/> 的取参方式交给转换函数。
/// 跳过的差异（dotnet/AGENTS.md 第 13 节「代码生成」）：随区域变化的 FormatStyle.SHORT 写法（<c>1/2/00</c>）、0000 与带符号的年份
/// （超出 .NET 1～9999）、Spring 的 <c>!</c> 字段默认值标记、标量属性的 <c>name[0]</c>（Java 系统异常）、含 pageNo 校验的行（与日期转换无关），
/// 以及查询串里的字面 <c>+</c>：MockMvc 按 URI 解码、保留 <c>+</c>，Tomcat 与 ASP.NET Core 都把查询串的 <c>+</c> 解码成空格。
/// </summary>
public class QueryDateProbeTests
{
    private sealed record ProbeRow(string Query, JsonElement Result);

    private static List<ProbeRow> Load(string file, string? kind)
    {
        var rows = new List<ProbeRow>();
        foreach (var line in System.IO.File.ReadAllLines(Path.Combine(AppContext.BaseDirectory, "Web", "testdata", file)))
        {
            var parts = line.Split('\t');
            var (rowKind, lang, query, result) = parts.Length == 4 ? (parts[0], parts[1], parts[2], parts[3]) : ("", parts[0], parts[1], parts[2]);
            if ((kind is not null && rowKind != kind) || lang != "-" || Skipped(query))
            {
                continue;
            }
            Assert.StartsWith("200 ", result, StringComparison.Ordinal);
            using var json = JsonDocument.Parse(result[4..]);
            rows.Add(new ProbeRow(query, json.RootElement.Clone()));
        }
        return rows;
    }

    private static bool Skipped(string query) =>
        query.Contains("pageNo", StringComparison.Ordinal) || query.Contains('+', StringComparison.Ordinal) || query.StartsWith('!') || query.Contains("1/2/00", StringComparison.Ordinal)
        || query.Contains("%2B12000", StringComparison.Ordinal) || query.Contains("=-0001", StringComparison.Ordinal)
        || query.Contains("=0000-", StringComparison.Ordinal) || query.Contains("Date[0]=", StringComparison.Ordinal)
        || query.Contains("Time[0]=", StringComparison.Ordinal);

    /// <summary>同 <c>ServletParameters.GetAllAsync</c>：取 <c>name</c>，没有时取 <c>name[]</c>。</summary>
    private static (IReadOnlyList<string> Plain, List<KeyValuePair<string, string?>> Indexed) Params(string query, string name)
    {
        var parsed = QueryHelpers.ParseQuery("?" + query);
        IReadOnlyList<string> plain = parsed.TryGetValue(name, out var values) ? [.. values!]
            : parsed.TryGetValue(name + "[]", out var brackets) ? [.. brackets!] : [];
        var indexed = parsed.Where(pair => pair.Key.StartsWith(name + "[", StringComparison.Ordinal))
            .Select(pair => new KeyValuePair<string, string?>(pair.Key, pair.Value[0])).ToList();
        return (plain, indexed);
    }

    private static string? Outcome<T>(Func<T> bind, Func<T, string?> format)
    {
        try
        {
            return "OK " + format(bind());
        }
        catch (ServiceException e)
        {
            return "ERR " + e.Message;
        }
    }

    private static string? Expected(JsonElement result, Func<JsonElement, string?> data) =>
        result.GetProperty("code").GetInt32() == 0 ? "OK " + data(result.GetProperty("data")) : "ERR " + result.GetProperty("msg").GetString();

    private static string? DateText(DateOnly? date) => date?.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture);

    private static string? JsonText(JsonElement element) => element.ValueKind == JsonValueKind.Null ? null : element.GetString();

    [Fact]
    public void LocalDateScalarMatchesJava()
    {
        var rows = Load("date-query-java-probe.tsv", "EQ");
        Assert.True(rows.Count >= 25, $"只有 {rows.Count} 行");
        var failures = new List<string>();
        foreach (var row in rows)
        {
            var (plain, _) = Params(row.Query, "birthDate");
            var got = Outcome(() => plain.Count == 0 ? null : QueryObjectBinder.ConvertScalar("birthDate", plain, QueryObjectBinder.LocalDate), DateText);
            var want = Expected(row.Result, data => JsonText(data.GetProperty("birthDate")));
            if (got != want)
            {
                failures.Add($"{row.Query}: {got} ≠ Java {want}");
            }
        }
        Assert.Empty(failures);
    }

    /// <summary>Java 的数组按实际长度（空串为 []，单值为一项）；这里只比较过滤用到的前两项，缺的为 null。</summary>
    [Fact]
    public void LocalDateRangeMatchesJava()
    {
        var rows = Load("date-query-java-probe.tsv", "BETWEEN");
        Assert.True(rows.Count >= 14, $"只有 {rows.Count} 行");
        var failures = new List<string>();
        foreach (var row in rows)
        {
            var (plain, indexed) = Params(row.Query, "birthDate");
            var got = Outcome(() => QueryObjectBinder.BindDateRange("birthDate", plain, indexed),
                range => range is null ? "null" : $"{DateText(range[0])},{DateText(range[1])}");
            var want = Expected(row.Result, data =>
            {
                var items = data.GetProperty("birthDate").EnumerateArray().Select(JsonText).ToList();
                return $"{items.ElementAtOrDefault(0)},{items.ElementAtOrDefault(1)}";
            });
            if (got != want)
            {
                failures.Add($"{row.Query}: {got} ≠ Java {want}");
            }
        }
        Assert.Empty(failures);
    }

    /// <summary>
    /// 带 <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c> 的 LocalDateTime 标量（JobLogPageReqVO 的 beginTime、endTime）：与 Go
    /// <c>internal/framework/web/testdata/datetime_format_probe.tsv</c> 同一份（JDK 17.0.17、Spring 6.2.19 的 DataBinder 实跑），每行
    /// [输入（\uXXXX 转义，String[] 用 | 分隔）, 源类型, null / LocalDateTime#toString / ERROR 消息]。带符号的 5 位年份是差异（.NET 只到 9999），
    /// 只断言报错。
    /// </summary>
    [Fact]
    public void AnnotatedLocalDateTimeScalarMatchesJava()
    {
        var lines = System.IO.File.ReadAllLines(Path.Combine(AppContext.BaseDirectory, "Web", "testdata", "datetime_format_probe.tsv"));
        Assert.Equal(43, lines.Length);
        static string Unescape(string text) => System.Text.RegularExpressions.Regex.Replace(text, @"\\u([0-9a-f]{4})",
            match => ((char)Convert.ToInt32(match.Groups[1].Value, 16)).ToString());
        static string? Iso(DateTime? value) => value?.ToString("yyyy-MM-dd'T'HH:mm:ss.fffffff", System.Globalization.CultureInfo.InvariantCulture);
        var failures = new List<string>();
        foreach (var line in lines)
        {
            var cols = line.Split('\t', 3);
            IReadOnlyList<string> values = cols[1] == "String[]" ? Unescape(cols[0]).Split('|') : [Unescape(cols[0])];
            var got = Outcome(() => QueryObjectBinder.ConvertAnnotatedScalar("beginTime", values, QueryObjectBinder.LocalDateTime), Iso);
            var want = Unescape(cols[2]);
            if (cols[0].StartsWith("+1", StringComparison.Ordinal))
            {
                Assert.StartsWith("ERR ", got, StringComparison.Ordinal);
                continue;
            }
            string? expected;
            if (want == "null")
            {
                expected = "OK ";
            }
            else if (want.StartsWith("ERROR ", StringComparison.Ordinal))
            {
                expected = "ERR 请求参数不正确:" + want["ERROR ".Length..];
            }
            else
            {
                Assert.True(JavaLocalDateConverter.TryParseIsoLocalDateTime(want, out var value), want);
                expected = "OK " + Iso(value);
            }
            if (got != expected)
            {
                failures.Add($"{cols[0]}: {got} ≠ Java {expected}");
            }
        }
        Assert.Empty(failures);
    }

    /// <summary>值按 ISO 本地日期时间比较；Java 保留到纳秒，.NET 截到 100 纳秒，期望值同样截断后比较。</summary>
    [Fact]
    public void LocalDateTimeScalarMatchesJava()
    {
        var rows = Load("datetime-query-java-probe.tsv", null);
        Assert.True(rows.Count >= 33, $"只有 {rows.Count} 行");
        static string? Iso(DateTime? value) => value?.ToString("yyyy-MM-dd'T'HH:mm:ss.fffffff", System.Globalization.CultureInfo.InvariantCulture);
        var failures = new List<string>();
        foreach (var row in rows)
        {
            var (plain, _) = Params(row.Query, "createTime");
            var got = Outcome(() => plain.Count == 0 ? null : QueryObjectBinder.ConvertScalar("createTime", plain, QueryObjectBinder.LocalDateTime), Iso);
            var want = Expected(row.Result, data =>
            {
                var text = JsonText(data.GetProperty("createTime"));
                if (text is null)
                {
                    return null;
                }
                Assert.True(JavaLocalDateConverter.TryParseIsoLocalDateTime(text, out var value), text);
                return Iso(value);
            });
            if (got != want)
            {
                failures.Add($"{row.Query}: {got} ≠ Java {want}");
            }
        }
        Assert.Empty(failures);
    }
}
