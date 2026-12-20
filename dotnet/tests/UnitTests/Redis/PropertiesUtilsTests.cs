using System.Globalization;
using System.Text;
using Xunit;
using Yudao.Framework.Common.Util;
using Yudao.Module.Infra.Redis;

namespace Yudao.UnitTests.Redis;

/// <summary>
/// Properties#load 的解析与 ConcurrentHashMap 遍历顺序（移植 Go <c>framework/javaprops</c> 的测试）：testdata/inputs 下每个文件
/// 解析后的顺序与键值，和 JDK 17.0.17 实跑的 testdata/expected.tsv 逐条一致。输入有 Redis 7.4、6.0 的 INFO 与 INFO commandstats
/// 原文、语法边界，以及按 spread(hash) 构造的桶冲突（树化、表长不足 64 时的 tryPresize、TreeBin 拆分与退回链表、同键覆盖）。
/// </summary>
public class PropertiesUtilsTests
{
    private static readonly string TestData = Path.Combine(AppContext.BaseDirectory, "Redis", "testdata");

    [Fact]
    public void MatchesJava()
    {
        var expected = ReadExpected();
        var files = Directory.GetFiles(Path.Combine(TestData, "inputs")).Order(StringComparer.Ordinal).ToList();
        Assert.Equal(28, files.Count);
        Assert.Equal(26, expected.Count);
        foreach (var file in files)
        {
            var name = Path.GetFileName(file);
            var text = Encoding.UTF8.GetString(System.IO.File.ReadAllBytes(file));
            var want = expected.GetValueOrDefault(name) ?? [];
            if (want is [{ Key: "!ERROR" }])
            {
                var exception = Assert.Throws<FormatException>(() => PropertiesUtils.Load(text));
                Assert.Equal(PropertiesUtils.MalformedUnicode, exception.Message);
                continue;
            }
            Assert.Equal(want, PropertiesUtils.Load(text));
        }
    }

    /// <summary>直接检查几处容易写错的模拟：初始表长、tryPresize 的跳跃与 lastRun 拆分。</summary>
    [Fact]
    public void TableShape()
    {
        var table = new ConcurrentHashMapOrder(8);
        Assert.Equal(16, table.SizeCtl);
        table.Put("a", "");
        Assert.Equal((16, 12), (table.Length, table.SizeCtl));
        // 「Aa」「BB」的 hashCode 相同：四段组合出 16 个同哈希的键。前 8 个追加后链表长 8；再覆盖第 1 个不扩容（binCount 为 1）；
        // 第 9 个追加时 binCount 为 8，表长 16 时 tryPresize(32) 一路扩到 128
        var keys = Enumerable.Range(0, 16)
            .Select(i => string.Concat(Enumerable.Range(0, 4).Select(bit => ((i >> (3 - bit)) & 1) == 0 ? "Aa" : "BB")))
            .ToList();
        foreach (var key in keys.Take(8))
        {
            table.Put(key, "");
        }
        table.Put(keys[0], "");
        Assert.Equal((16, 9), (table.Length, table.Count));
        table.Put(keys[8], "");
        Assert.Equal((128, 96), (table.Length, table.SizeCtl));
        // 表长已到 64 以上：第 10 个先追加到链表末尾，再整条转成 TreeBin（顺序不变）；之后的新键放在 first 链最前面
        table.Put(keys[9], "");
        var index = (table.Length - 1) & ConcurrentHashMapOrder.Spread(keys[0]);
        var bin = table.BinAt(index)!.Value;
        Assert.True(bin.Tree);
        Assert.Equal(keys[0], bin.Keys[0]);
        Assert.Equal(keys[9], bin.Keys[^1]);
        table.Put(keys[10], "");
        Assert.Equal(keys[10], table.BinAt(index)!.Value.Keys[0]);
    }

    /// <summary>RESP3 的 INFO 是 verbatim string，StackExchange.Redis 转字符串时带 <c>txt:</c>（Redis 7.4 实测），去掉后再解析。</summary>
    [Fact]
    public void StripVerbatimFormat()
    {
        Assert.Equal("# Commandstats\r\ncmdstat_get:calls=1,usec=6\r\n",
            RedisMonitorService.StripVerbatimFormat("txt:# Commandstats\r\ncmdstat_get:calls=1,usec=6\r\n"));
        Assert.Equal("txt", RedisMonitorService.StripVerbatimFormat("txt"));
        var stats = RedisMonitorService.BuildCommandStats(PropertiesUtils.Load(
            RedisMonitorService.StripVerbatimFormat("txt:# Commandstats\r\ncmdstat_get:calls=1,usec=6,usec_per_call=6.00\r\n")));
        Assert.Equal(("get", 1L, 6L), (stats[0].Command, stats[0].Calls, stats[0].Usec));
    }

    /// <summary>RedisConvert#build：去掉 cmdstat_ 前缀；calls、usec 取到逗号为止按 Long#valueOf 解析，取不到或不是整数时报错。</summary>
    [Fact]
    public void BuildCommandStats()
    {
        var stats = RedisMonitorService.BuildCommandStats([
            new("cmdstat_info", "calls=3,usec=120,usec_per_call=40.00,rejected_calls=0,failed_calls=0"),
            new("other", "calls=+1,usec=-2,"),
        ]);
        Assert.Equal(["info", ""], stats.Select(stat => stat.Command));
        Assert.Equal([3L, 1L], stats.Select(stat => stat.Calls));
        Assert.Equal([120L, -2L], stats.Select(stat => stat.Usec));
        Assert.Throws<FormatException>(() => RedisMonitorService.BuildCommandStats([new("cmdstat_x", "calls=1,usec=2")]));
        Assert.Throws<FormatException>(() => RedisMonitorService.BuildCommandStats([new("cmdstat_x", "calls=1x,usec=2,")]));
        Assert.Throws<FormatException>(() => RedisMonitorService.BuildCommandStats([new("cmdstat_x", "calls=,usec=2,")]));
        Assert.Throws<FormatException>(() => RedisMonitorService.BuildCommandStats([new("cmdstat_x", "calls=9223372036854775808,usec=2,")]));
    }

    /// <summary>按文件分组；空文件、只有注释的文件没有行。<c>!ERROR</c> 表示 Java 抛 IllegalArgumentException。</summary>
    private static Dictionary<string, List<KeyValuePair<string, string>>> ReadExpected()
    {
        var result = new Dictionary<string, List<KeyValuePair<string, string>>>(StringComparer.Ordinal);
        foreach (var line in System.IO.File.ReadAllLines(Path.Combine(TestData, "expected.tsv"), Encoding.UTF8))
        {
            var parts = line.Split('\t', 3);
            Assert.Equal(3, parts.Length);
            Assert.NotEqual("!ORDER", parts[1]);
            if (!result.TryGetValue(parts[0], out var list))
            {
                result[parts[0]] = list = [];
            }
            list.Add(parts[1] == "!ERROR" ? new(parts[1], parts[2]) : new(Unescape(parts[1]), Unescape(parts[2])));
        }
        return result;
    }

    /// <summary>还原探针的转义：<c>\\</c> 与 <c>\uXXXX</c>（UTF-16 码元）。</summary>
    private static string Unescape(string text)
    {
        var builder = new StringBuilder(text.Length);
        for (var i = 0; i < text.Length; i++)
        {
            var c = text[i];
            if (c != '\\')
            {
                builder.Append(c);
                continue;
            }
            if (text[i + 1] == '\\')
            {
                builder.Append('\\');
                i++;
                continue;
            }
            builder.Append((char)int.Parse(text.AsSpan(i + 2, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
            i += 5;
        }
        return builder.ToString();
    }
}
