using System.Globalization;
using System.Text.Json;
using Microsoft.AspNetCore.WebUtilities;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象的数值字段逐条对照 Java 实跑：代码生成 pageReqVO.vm 的不带注解 Integer、Long、BigDecimal、Double、Float 标量，与 BETWEEN 的
/// <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c> Integer[]、Long[]、BigDecimal[]、Double[]、Float[]，在 Java 基线 9be291b8 的
/// Spring 6.2.19 MockMvc（WebConversionService 与 yudao GlobalExceptionHandler，探针 <c>dotnet/artifacts/r54/numeric-query-probe/NumericQueryProbe.java</c>，
/// 不入库）上的结果 <c>testdata/numeric-query-java-probe.tsv</c>。BigDecimal 按 Java <c>toString</c> 逐字比较（无标度整数与标度都要相同，
/// <c>1E+2</c> 与 100 不同），整数与浮点按值比较，数组只比较过滤用到的前两项。
/// MockMvc 按 URI 解码、保留字面 <c>+</c>，这里先换成 <c>%2B</c> 再按查询串解码。布尔字段的行不在这里比较。
/// 十六进制浮点与超出 .NET decimal 的 BigDecimal 同 Java 照常转换（e9d72ab 之前 .NET 报参数错误）。已记录的差异（dotnet/AGENTS.md 第 13 节
/// 「代码生成」）单独断言 .NET 的结果：Long[] 收到符合日期格式的文本时 Java 转成毫秒、.NET 按数字报错。
/// </summary>
public class QueryNumberProbeTests
{
    private static readonly Dictionary<string, (QueryObjectBinder.NumberKind Kind, bool Array)> Fields = new()
    {
        ["count"] = (QueryObjectBinder.NumberKind.Int32, false),
        ["total"] = (QueryObjectBinder.NumberKind.Int64, false),
        ["amount"] = (QueryObjectBinder.NumberKind.BigDecimal, false),
        ["score"] = (QueryObjectBinder.NumberKind.Double, false),
        ["ratio"] = (QueryObjectBinder.NumberKind.Float, false),
        ["level"] = (QueryObjectBinder.NumberKind.Int32, true),
        ["serial"] = (QueryObjectBinder.NumberKind.Int64, true),
        ["price"] = (QueryObjectBinder.NumberKind.BigDecimal, true),
        ["weight"] = (QueryObjectBinder.NumberKind.Double, true),
        ["rate"] = (QueryObjectBinder.NumberKind.Float, true),
    };

    private const string SerialDate = "serial=2000-01-02%2000:00:00";

    private sealed record ProbeRow(string Query, JsonElement Result);

    private static List<ProbeRow> Load()
    {
        var rows = new List<ProbeRow>();
        foreach (var line in System.IO.File.ReadAllLines(Path.Combine(AppContext.BaseDirectory, "Web", "testdata", "numeric-query-java-probe.tsv")))
        {
            var parts = line.Split('\t');
            Assert.Equal(2, parts.Length);
            Assert.StartsWith("200 ", parts[1], StringComparison.Ordinal);
            using var json = JsonDocument.Parse(parts[1][4..]);
            rows.Add(new ProbeRow(parts[0], json.RootElement.Clone()));
        }
        return rows;
    }

    private static string FieldOf(string query) => query[..query.IndexOfAny(['=', '['])];

    private static (IReadOnlyList<string> Plain, List<KeyValuePair<string, string?>> Indexed) Params(string query, string name)
    {
        var parsed = QueryHelpers.ParseQuery("?" + query.Replace("+", "%2B", StringComparison.Ordinal));
        IReadOnlyList<string> plain = parsed.TryGetValue(name, out var values) ? [.. values!]
            : parsed.TryGetValue(name + "[]", out var brackets) ? [.. brackets!] : [];
        var indexed = parsed.Where(pair => pair.Key.StartsWith(name + "[", StringComparison.Ordinal) && pair.Key != name + "[]")
            .Select(pair => new KeyValuePair<string, string?>(pair.Key, pair.Value[0])).ToList();
        return (plain, indexed);
    }

    private static string Canonical(object? value) => value switch
    {
        null => "null",
        BigDecimal number => number.ToString(),
        double number => number.ToString("R", CultureInfo.InvariantCulture),
        float number => number.ToString("R", CultureInfo.InvariantCulture),
        IFormattable number => number.ToString(null, CultureInfo.InvariantCulture),
        _ => value.ToString()!,
    };

    /// <summary>Java 输出的 toString 按目标类型读回再规范化。</summary>
    private static string JavaCanonical(string? text, QueryObjectBinder.NumberKind kind)
    {
        if (text is null or "null")
        {
            return "null";
        }
        if (kind.JavaType == "java.math.BigDecimal")
        {
            return text;
        }
        // 各分支先装箱：否则 switch 表达式的类型是 double，float 会被放宽
        var value = kind.JavaType switch
        {
            "java.lang.Integer" or "java.lang.Long" => (object)long.Parse(text, CultureInfo.InvariantCulture),
            "java.lang.Double" => (object)double.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture),
            _ => (object)float.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture),
        };
        return Canonical(value);
    }

    private static string Got(string query, string name, QueryObjectBinder.NumberKind kind, bool array)
    {
        var (plain, indexed) = Params(query, name);
        try
        {
            if (array)
            {
                var range = QueryObjectBinder.BindNumberRange(name, plain, indexed, kind);
                return range is null ? "OK absent" : $"OK {Canonical(range[0])},{Canonical(range[1])}";
            }
            return "OK " + Canonical(QueryObjectBinder.ConvertNumberScalar(name, plain, kind));
        }
        catch (ServiceException e)
        {
            return "ERR " + e.Message;
        }
    }

    private static string Want(JsonElement result, string name, QueryObjectBinder.NumberKind kind, bool array)
    {
        if (result.GetProperty("code").GetInt32() != 0)
        {
            return "ERR " + result.GetProperty("msg").GetString();
        }
        var data = result.GetProperty("data");
        var text = data.TryGetProperty(name, out var value) ? value.GetString() : null;
        if (!array)
        {
            return "OK " + JavaCanonical(text, kind);
        }
        var items = text is null || text == "[]" ? [] : text[1..^1].Split(", ");
        return $"OK {JavaCanonical(items.ElementAtOrDefault(0), kind)},{JavaCanonical(items.ElementAtOrDefault(1), kind)}";
    }

    [Fact]
    public void NumberQueriesMatchJava()
    {
        var rows = Load().Where(row => Fields.ContainsKey(FieldOf(row.Query))).ToList();
        Assert.True(rows.Count >= 280, $"只有 {rows.Count} 行");
        var failures = new List<string>();
        var compared = 0;
        foreach (var row in rows)
        {
            var name = FieldOf(row.Query);
            var (kind, array) = Fields[name];
            var got = Got(row.Query, name, kind, array);
            string want;
            if (row.Query == SerialDate)
            {
                Assert.Equal("[946742400000]", row.Result.GetProperty("data").GetProperty("serial").GetString());
                want = "ERR 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Long[]' for property 'serial'; "
                    + "For input string: \"2000-01-0200:00:00\"";
            }
            else
            {
                want = Want(row.Result, name, kind, array);
                compared++;
            }
            if (got != want)
            {
                failures.Add($"{row.Query}: {got} ≠ {want}");
            }
        }
        Assert.Empty(failures);
        Assert.Equal(rows.Count - 1, compared);
    }

    /// <summary>
    /// 同一个下标出现多次：Spring 把 String[] 转成元素类型，先转第一个，失败回退逗号连接的整串（来源类型 String[]）。期望取自 e9d72ab 独立验收的
    /// Java 9be291b8 MVC 实跑（Double[] score、Float[] rate 的 BETWEEN，两库相同；e9d72ab 及之前 .NET 只转第一个，失败文案为 String 与第一个值）。
    /// </summary>
    [Theory]
    [InlineData("score", "1.5,0.5", "OK 1.5,null")]
    [InlineData("score", "0.5,bad", "OK 0.5,null")]
    [InlineData("score", ",1.5", "OK null,null")]
    [InlineData("score", "bad,0.5", "ERR 请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type 'java.lang.Double' for property 'score[0]'; For input string: \"bad,0.5\"")]
    [InlineData("rate", "2.5,0.1", "OK 2.5,null")]
    [InlineData("rate", "0.1,bad", "OK 0.1,null")]
    [InlineData("rate", ",2.5", "OK null,null")]
    [InlineData("rate", "bad,0.1", "ERR 请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type 'java.lang.Float' for property 'rate[0]'; For input string: \"bad,0.1\"")]
    public void RepeatedIndexMatchesJava(string name, string values, string want)
    {
        var kind = name == "score" ? QueryObjectBinder.NumberKind.Double : QueryObjectBinder.NumberKind.Float;
        var all = values.Split(',');
        var key = name + "[0]";
        string got;
        try
        {
            var range = QueryObjectBinder.BindNumberRange(name, [], [new(key, all[0])], kind, new Dictionary<string, IReadOnlyList<string>> { [key] = all });
            got = $"OK {Canonical(range![0])},{Canonical(range[1])}";
        }
        catch (ServiceException e)
        {
            got = "ERR " + e.Message;
        }
        Assert.Equal(want, got);
    }
}
