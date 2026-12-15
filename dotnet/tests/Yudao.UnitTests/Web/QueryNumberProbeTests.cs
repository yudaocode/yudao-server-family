using System.Globalization;
using System.Text.Json;
using Microsoft.AspNetCore.WebUtilities;
using Xunit;
using Yudao.Framework.Common;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象的数值字段逐条对照 Java 实跑：代码生成 pageReqVO.vm 的不带注解 Integer、Long、BigDecimal、Double、Float 标量，与 BETWEEN 的
/// <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c> Integer[]、Long[]、BigDecimal[]、Double[]、Float[]，在 Java 基线 9be291b8 的
/// Spring 6.2.19 MockMvc（WebConversionService 与 yudao GlobalExceptionHandler，探针 <c>dotnet/artifacts/r54/numeric-query-probe/NumericQueryProbe.java</c>，
/// 不入库）上的结果 <c>testdata/numeric-query-java-probe.tsv</c>。数值按值比较（BigDecimal 的 <c>1E+2</c> 与 100 相同），数组只比较过滤用到的前两项。
/// MockMvc 按 URI 解码、保留字面 <c>+</c>，这里先换成 <c>%2B</c> 再按查询串解码。布尔字段的行不在这里比较。
/// 已记录的差异（dotnet/AGENTS.md 第 13 节「代码生成」）单独断言 .NET 的结果：十六进制浮点 Java 接受、.NET 报错；Long[] 收到符合日期格式的文本时
/// Java 转成毫秒、.NET 按数字报错；超出 .NET decimal 的 BigDecimal Java 照常绑定、.NET 报参数错误。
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

    private static readonly HashSet<string> HexFloat = ["score=0x1p3", "ratio=0x1p3", "score=0x1.8p1"];

    private static readonly HashSet<string> DecimalOutOfRange =
    [
        "amount=1e400", "amount=1e-400", "amount=12345678901234567890123456789012.5", "amount=0.0000000000000000000000000000001",
        "amount=99999999999999999999999999999", "amount=79228162514264337593543950336",
    ];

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
        decimal number => number.ToString("G29", CultureInfo.InvariantCulture),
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
        object value = kind.JavaType switch
        {
            "java.lang.Integer" or "java.lang.Long" => long.Parse(text, CultureInfo.InvariantCulture),
            "java.math.BigDecimal" => decimal.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture),
            "java.lang.Double" => double.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture),
            _ => float.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture),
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
            if (HexFloat.Contains(row.Query))
            {
                Assert.Equal(0, row.Result.GetProperty("code").GetInt32());
                want = $"ERR 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type '{kind.JavaType}' for property '{name}'; "
                    + $"For input string: \"{row.Query[(name.Length + 1)..]}\"";
            }
            else if (DecimalOutOfRange.Contains(row.Query))
            {
                Assert.Equal(0, row.Result.GetProperty("code").GetInt32());
                want = "ERR 请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.math.BigDecimal' for property 'amount'; "
                    + "Value was either too large or too small for a Decimal.";
            }
            else if (row.Query == SerialDate)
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
        Assert.True(compared >= 270, $"只逐条对照了 {compared} 行");
    }
}
