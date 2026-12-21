using System.Globalization;
using System.Text;
using Xunit;
using Yudao.Module.System.Job;

namespace Yudao.UnitTests.Job;

/// <summary>
/// DemoJob 的键顺序：与 JDK 17 的 ConcurrentHashMap 遍历顺序对照（<c>testdata/chm_order.tsv</c> 与 Go
/// <c>internal/system/job/testdata</c> 同一份，由 ChmOrder.java 生成：按编号升序放入，记录 keySet 顺序）。
/// </summary>
public class ConcurrentHashMapOrderTests
{
    private static List<long> Parse(string text) =>
        [.. text.Split(' ', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Select(item => long.Parse(item, CultureInfo.InvariantCulture))];

    [Fact]
    public void MatchesJdk17Probe()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Job", "testdata", "chm_order.tsv");
        var total = 0;
        var mismatched = new List<string>();
        foreach (var line in File.ReadLines(path, Encoding.UTF8))
        {
            if (line.Length == 0)
            {
                continue;
            }
            var parts = line.Split('\t', 2);
            var keys = Parse(parts[0]);
            var want = Parse(parts[1]);
            total++;
            if (!ConcurrentHashMapOrder.KeyOrder(keys).SequenceEqual(want) && mismatched.Count < 3)
            {
                mismatched.Add($"keys=[{string.Join(' ', keys)}]");
            }
        }
        Assert.Equal(600, total);
        Assert.Empty(mismatched);
    }

    [Fact]
    public void JsonStringEscapesLikeJackson()
    {
        var output = new StringBuilder();
        DemoJob.AppendJsonString(output, "用户数量：3\"\\\n\u0001\u001f\t\r\b\f");
        Assert.Equal("\"用户数量：3\\\"\\\\\\n\\u0001\\u001F\\t\\r\\b\\f\"", output.ToString());
    }
}
