using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Text;
using Xunit;
using Yudao.Framework.Job;

namespace Yudao.UnitTests.Job;

/// <summary>
/// 逐条对照 Quartz 2.5.2 实跑的结果（JDK 17.0.17，类加载在 2026 年，MAX_YEAR 为 2126），样本与 Go
/// <c>internal/framework/job/testdata</c> 同一份：<c>quartz_probe.tsv.gz</c> 9740 条（编号首字母 f 原 4000 条、d 夏令时、r 字符级随机、
/// m 带毫秒的起点），每条是时区、起点毫秒、十六进制 UTF-8 的表达式与期望输出（<c>INVALID</c>，或从起点起连续 5 次触发的毫秒 / <c>END</c> / <c>EXC</c>）；
/// <c>year_bound_probe.tsv</c> 210 条年份与日历边界。<c>parse_errors.tsv</c> 是同一批表达式在 Quartz 2.5.2 上的 ParseException 消息与偏移
/// （JDK 25 实跑，见 <c>parse_errors.jdk</c>，由 <c>tools/run_parse_probe.sh</c> 生成）。
/// 每条样本限 2 秒，超时的样本记为挂起并让用例失败，不拖住整个测试。
/// </summary>
public class CronQuartzProbeTests
{
    private const int MaxYear = 2126;
    private const int ExpectedSamples = 9740;
    private const int ExpectedYearBoundSamples = 210;
    private static readonly TimeSpan PerSampleLimit = TimeSpan.FromSeconds(2);

    private static readonly string TestData = Path.Combine(AppContext.BaseDirectory, "Job", "testdata");

    private sealed record Sample(string Id, string Zone, long StartMillis, string Expression, string Expected);

    [Fact]
    public void MatchesQuartzProbeSamples()
    {
        var samples = ReadSamples(OpenGzip("quartz_probe.tsv.gz"));
        Assert.Equal(ExpectedSamples, samples.Count);

        var zones = new Dictionary<string, TimeZoneInfo>();
        foreach (var zone in samples.Select(s => s.Zone).Distinct())
        {
            zones[zone] = TimeZoneInfo.FindSystemTimeZoneById(zone);
        }

        var results = RunWithWatchdog(samples, sample => Probe(sample.Expression, sample.StartMillis, zones[sample.Zone]));

        var mismatched = new List<string>();
        var hung = new List<string>();
        var zoneDependent = new List<string>();
        var zoneSkippedTotal = 0;
        var valid = 0;
        for (var i = 0; i < samples.Count; i++)
        {
            var sample = samples[i];
            var got = results[i];
            var zoneDiffers = !TzdataMatchesJdk(sample.Zone, zones[sample.Zone]);
            if (zoneDiffers)
            {
                zoneSkippedTotal++;
            }
            if (sample.Expected != "INVALID")
            {
                valid++;
            }
            if (got is null)
            {
                hung.Add($"{sample.Id} {sample.Zone} \"{sample.Expression}\"");
            }
            else if (got != sample.Expected)
            {
                // 本机 tzdata 与 JDK 不同的时区单列，不算实现不一致（Go 的 tzdataMatchesJDK 是整个时区跳过，这里照常计算、只把不一致单列）
                (zoneDiffers && ZoneDependent(sample) ? zoneDependent : mismatched).Add($"{sample.Id} {sample.Zone} \"{Escape(sample.Expression)}\" 起点 {sample.StartMillis}：期望 {sample.Expected}，实际 {got}");
            }
        }

        Report(
            $"quartz_probe: 总 {samples.Count}，有效 {valid}，一致 {samples.Count - mismatched.Count - hung.Count - zoneDependent.Count}，"
            + $"不一致 {mismatched.Count}，挂起 {hung.Count}，tzdata 与 JDK 不同的时区的样本 {zoneSkippedTotal}（其中因 tzdata 不同而不一致 {zoneDependent.Count}）");
        foreach (var line in mismatched.Concat(hung).Concat(zoneDependent))
        {
            Report("  " + line);
        }

        // 证据：把 Casablanca 换成固定 +01:00 的自定义时区（JDK 在 2026-10-31 之后的偏移）重算，因 tzdata 不同而不一致的样本有多少转为一致
        var fixedZone = TimeZoneInfo.CreateCustomTimeZone("Africa/Casablanca+01", TimeSpan.FromHours(1), "Casablanca+01", "Casablanca+01");
        var casablanca = samples.Where((s, i) => results[i] is { } g && g != s.Expected && s.Zone == "Africa/Casablanca").ToList();
        var fixedMatches = casablanca.Count(s => Probe(s.Expression, s.StartMillis, fixedZone) == s.Expected);
        Report($"Casablanca 不一致 {casablanca.Count} 条，换成固定 +01:00 的自定义时区后一致 {fixedMatches} 条");

        Assert.Empty(hung);
        Assert.Empty(mismatched);
        // 原 4000 条（f 组）全部一致，不允许单列为 tzdata 差异
        Assert.DoesNotContain(zoneDependent, line => line.StartsWith('f'));
        Assert.True(zoneDependent.Count <= 100, $"因 tzdata 不同而不一致的样本 {zoneDependent.Count} 条，超出预期");
    }

    [Fact]
    public void MatchesQuartzYearBoundSamples()
    {
        var samples = ReadSamples(new StreamReader(Path.Combine(TestData, "year_bound_probe.tsv"), Encoding.UTF8));
        Assert.Equal(ExpectedYearBoundSamples, samples.Count);
        var zones = samples.Select(s => s.Zone).Distinct().ToDictionary(z => z, TimeZoneInfo.FindSystemTimeZoneById);

        var results = RunWithWatchdog(samples, sample => Probe(sample.Expression, sample.StartMillis, zones[sample.Zone]));

        var mismatched = new List<string>();
        var hung = new List<string>();
        var invalid = 0;
        for (var i = 0; i < samples.Count; i++)
        {
            var sample = samples[i];
            if (sample.Expected == "INVALID")
            {
                invalid++;
            }
            if (results[i] is null)
            {
                hung.Add($"{sample.Id} \"{sample.Expression}\"");
            }
            else if (results[i] != sample.Expected)
            {
                mismatched.Add($"{sample.Id} {sample.Zone} \"{sample.Expression}\" 起点 {sample.StartMillis}：期望 {sample.Expected}，实际 {results[i]}");
            }
        }
        Report($"year_bound_probe: 总 {samples.Count}，Java 判为不正确 {invalid}，不一致 {mismatched.Count}，挂起 {hung.Count}");
        foreach (var line in mismatched.Concat(hung))
        {
            Report("  " + line);
        }
        Assert.Empty(hung);
        Assert.Empty(mismatched);
    }

    /// <summary>ParseException 的消息与偏移与 Quartz 2.5.2 一致；<c>Illegal cron expression format (…)</c> 里的 JDK 文案随 JDK 版本变，只比到异常类名（NumberFormatException 的文案整条比较）。</summary>
    [Fact]
    public void ParseErrorsMatchQuartz()
    {
        var oracle = File.ReadAllLines(Path.Combine(TestData, "parse_errors.tsv"), Encoding.UTF8)
            .Select(line => line.Split('\t')).ToDictionary(f => f[0]);
        var samples = ReadSamples(OpenGzip("quartz_probe.tsv.gz"))
            .Concat(ReadSamples(new StreamReader(Path.Combine(TestData, "year_bound_probe.tsv"), Encoding.UTF8))).ToList();
        Assert.Equal(ExpectedSamples + ExpectedYearBoundSamples, oracle.Count);
        Assert.Equal(oracle.Count, samples.Count);

        var mismatched = new List<string>();
        var compared = 0;
        var javaException = 0;
        foreach (var sample in samples)
        {
            var row = oracle[sample.Id];
            CronParseException? parse = null;
            try
            {
                _ = new CronExpression(sample.Expression, TimeZoneInfo.Utc, MaxYear, TimeProvider.System);
            }
            catch (CronParseException e)
            {
                parse = e;
            }
            if (row[1] == "VALID")
            {
                if (parse is not null)
                {
                    mismatched.Add($"{sample.Id} \"{Escape(sample.Expression)}\"：Quartz 接受，这里报 {parse.Message}");
                }
                continue;
            }
            Assert.Equal("P", row[1]); // 样本里没有 ParseException 之外的异常
            var javaOffset = int.Parse(row[2], CultureInfo.InvariantCulture);
            var javaMessage = Encoding.UTF8.GetString(Convert.FromHexString(row[3]));
            if (parse is null)
            {
                mismatched.Add($"{sample.Id} \"{Escape(sample.Expression)}\"：Quartz 报 {javaMessage}，这里接受");
                continue;
            }
            compared++;
            const string Illegal = "Illegal cron expression format (";
            bool messageMatches;
            if (javaMessage.StartsWith(Illegal, StringComparison.Ordinal) && !javaMessage.Contains("NumberFormatException", StringComparison.Ordinal))
            {
                javaException++;
                var javaClass = javaMessage[..javaMessage.IndexOfAny([':', ')'])];
                messageMatches = parse.Message.StartsWith(javaClass, StringComparison.Ordinal);
            }
            else
            {
                messageMatches = parse.Message == javaMessage;
            }
            if (!messageMatches || parse.ErrorOffset != javaOffset)
            {
                mismatched.Add($"{sample.Id} \"{Escape(sample.Expression)}\"：Quartz ({javaOffset}) {javaMessage}，这里 ({parse.ErrorOffset}) {parse.Message}");
            }
        }
        Report($"parse_errors: 比较 {compared} 条 ParseException（其中只比异常类名的 JDK 运行时异常 {javaException} 条），不一致 {mismatched.Count}");
        foreach (var line in mismatched.Take(50))
        {
            Report("  " + line);
        }
        Assert.Empty(mismatched);
    }

    /// <summary>
    /// Go 纯逻辑部分（没有 Java oracle）：下面 6 个表达式 Java 展开年份时耗尽 256 MB 堆或数值回绕不终止，这里按迭代次数上限报表达式不正确；
    /// 超过 2999 的单个年份与范围记为哨兵，不进入日历换算。预算按整个表达式累计。
    /// </summary>
    [Fact]
    public void YearExpansionIsBounded()
    {
        foreach (var expression in new[]
        {
            "0 0 0 1 1 ? 1970-2147483647", "0 0 0 1 1 ? 2147483640-2147483647", "0 0 0 1 1 ? 3001-2147483646",
            "0 0 0 1 1 ? 0-2147483647/2", "0 0 0 1 1 ? 1970-2147483646/7", "0 0 0 1 1 ? 2147483000-2147483647/1000",
        })
        {
            var started = Stopwatch.StartNew();
            Assert.False(IsValid(expression), expression);
            Assert.True(started.Elapsed < TimeSpan.FromSeconds(10), expression);
        }

        static string Years(int n) => string.Join(',', Enumerable.Repeat("1970-2999", n)); // 每段 1030 次
        static string Repeat(string token, int n) => string.Join(',', Enumerable.Repeat(token, n));
        Assert.False(IsValid("0 0 0 1 1 ? " + Years(1100)), "年份 1100 段（1,133,000 次）");
        Assert.False(IsValid(Repeat("0-59", 310) + " 0 0 1 1 ? " + Years(1000)), "秒 310 段加年份 1000 段（1,048,605 次）");
        Assert.False(IsValid("0 0 0 " + Repeat("LW", 21) + " * ? " + Years(1018)), "LW 21 个加年份 1018 段");
        Assert.True(IsValid("0 0 0 1 1 ? " + Years(1000)), "年份 1000 段（1,030,000 次）合计不超过预算");
        Assert.True(IsValid("0 0 0 " + Repeat("LW", 20) + " * ? " + Years(1018)), "恰好 2^20 次应照常解析");

        // 2999 也大于 MAX_YEAR（2126），getTimeAfter 到那一年即返回 null：只有 2100 触发一次
        var start = new DateTimeOffset(2026, 12, 7, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        var once2100 = new DateTimeOffset(2100, 1, 1, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds() + "\tEND";
        Assert.Equal("END", Probe("0 0 0 1 1 ? 2147483646", start, TimeZoneInfo.Utc));
        Assert.Equal("END", Probe("0 0 0 1 1 ? 3000-3005,2147483000", start, TimeZoneInfo.Utc));
        Assert.Equal(once2100, Probe("0 0 0 1 1 ? 2100,2999-3001", start, TimeZoneInfo.Utc));
    }

    [Fact]
    public void ExpressionLengthIsBounded()
    {
        const string Base = "0 0 0 * * ?";
        var padded = Base + new string(' ', CronExpression.MaxExpressionLength - Base.Length);
        Assert.True(IsValid(padded), "恰好等于上限的照常解析");
        Assert.False(IsValid(padded + " "), "超过上限按不正确拒绝");
    }

    private static bool IsValid(string expression)
    {
        try
        {
            _ = new CronExpression(expression, TimeZoneInfo.Utc, MaxYear, TimeProvider.System);
            return true;
        }
        catch (CronParseException)
        {
            return false;
        }
    }

    /// <summary>同 Go <c>probe</c>：INVALID，或从起点起连续 5 次触发的毫秒、END、EXC，以制表符连接。</summary>
    private static string Probe(string expression, long startMillis, TimeZoneInfo zone)
    {
        CronExpression cron;
        try
        {
            cron = new CronExpression(expression, zone, MaxYear, TimeProvider.System);
        }
        catch (CronParseException)
        {
            return "INVALID";
        }
        var parts = new List<string>();
        var at = DateTimeOffset.FromUnixTimeMilliseconds(startMillis);
        for (var i = 0; i < 5; i++)
        {
            DateTimeOffset? next;
            try
            {
                next = cron.GetNextValidTimeAfter(at);
            }
            catch (CronComputeException)
            {
                parts.Add("EXC");
                return string.Join('\t', parts);
            }
            if (next is not { } value)
            {
                parts.Add("END");
                break;
            }
            parts.Add(value.ToUnixTimeMilliseconds().ToString(CultureInfo.InvariantCulture));
            at = value;
        }
        return string.Join('\t', parts);
    }

    /// <summary>
    /// 本机时区库与 JDK 的偏移探针（Java <c>TimeZone#getOffset</c> 实测）：
    /// Africa/Casablanca 在 2026-10-31T23:00:59Z 的 JDK 偏移为 +01:00，本机 macOS 的 zoneinfo 为 +00:00（Go 的 tzdataMatchesJDK 同一条探针）；
    /// America/Santiago 在 2042-09-06T04:00:00Z（智利夏令时从 9 月第一个周六 24:00 开始，JDK 的偏移仍是 -04:00）本机为 -03:00：
    /// .NET 把 2037 年之后沿用的规则 <c>M9.1.6/24</c> 的 24:00 当成当天 00:00，夏令时提前一天开始。
    /// </summary>
    private static readonly Dictionary<string, (long Instant, int OffsetSeconds)> ZoneProbes = new()
    {
        ["Africa/Casablanca"] = (1793487659000, 3600),
        ["America/Santiago"] = (2293588800000, -14400),
    };

    private static bool TzdataMatchesJdk(string zone, TimeZoneInfo info) =>
        !ZoneProbes.TryGetValue(zone, out var probe)
        || info.GetUtcOffset(DateTimeOffset.FromUnixTimeMilliseconds(probe.Instant)) == TimeSpan.FromSeconds(probe.OffsetSeconds);

    /// <summary>
    /// 不一致能否归因于 tzdata：Casablanca 的 JDK 与本机偏移在整个测试期间都不同；Santiago 只在 2037 年之后（.NET 沿用规则的区间）。
    /// </summary>
    private static bool ZoneDependent(Sample sample) =>
        sample.Zone == "Africa/Casablanca"
        || (sample.Zone == "America/Santiago"
            && sample.Expected.Split('\t').Any(p => long.TryParse(p, CultureInfo.InvariantCulture, out var ms) && ms >= 2_114_380_800_000L));

    private static StreamReader OpenGzip(string name) =>
        new(new GZipStream(File.OpenRead(Path.Combine(TestData, name)), CompressionMode.Decompress), Encoding.UTF8);

    private static List<Sample> ReadSamples(StreamReader reader)
    {
        using (reader)
        {
            var samples = new List<Sample>();
            while (reader.ReadLine() is { } line)
            {
                var fields = line.Split('\t');
                samples.Add(new Sample(
                    fields[0],
                    fields[1],
                    long.Parse(fields[2], CultureInfo.InvariantCulture),
                    new UTF8Encoding(false, true).GetString(Convert.FromHexString(fields[3])),
                    string.Join('\t', fields[4..])));
            }
            return samples;
        }
    }

    private static string Escape(string text) => text.Replace("\t", "\\t", StringComparison.Ordinal).Replace("\n", "\\n", StringComparison.Ordinal);

    /// <summary>
    /// 在专用线程上顺序计算，单条超过 <see cref="PerSampleLimit"/> 时放弃该线程、记为 null（挂起）并从下一条继续；
    /// 超过 5 条挂起时放弃剩余样本。
    /// </summary>
    private static string?[] RunWithWatchdog(IReadOnlyList<Sample> samples, Func<Sample, string> compute)
    {
        var results = new string?[samples.Count];
        var gate = new object();
        var next = 0;
        var hangs = 0;
        while (next < samples.Count && hangs <= 5)
        {
            var start = next;
            var current = start;
            var startedAt = Stopwatch.GetTimestamp();
            var abandoned = false;
            var finished = false;
            var worker = new Thread(() =>
            {
                for (var i = start; i < samples.Count; i++)
                {
                    lock (gate)
                    {
                        if (abandoned)
                        {
                            return;
                        }
                        current = i;
                        startedAt = Stopwatch.GetTimestamp();
                    }
                    var result = compute(samples[i]);
                    lock (gate)
                    {
                        if (abandoned)
                        {
                            return;
                        }
                        results[i] = result;
                    }
                }
                lock (gate)
                {
                    finished = true;
                }
            })
            {
                IsBackground = true,
                Name = "cron-probe",
            };
            worker.Start();
            while (true)
            {
                if (worker.Join(10))
                {
                    next = samples.Count;
                    break;
                }
                lock (gate)
                {
                    if (!finished && Stopwatch.GetElapsedTime(startedAt) > PerSampleLimit && results[current] is null)
                    {
                        abandoned = true;
                        hangs++;
                        next = current + 1;
                        break;
                    }
                }
            }
        }
        return results;
    }

    /// <summary>设置环境变量 CRON_REPORT_FILE 时把汇总追加到该文件（harness 用），同时写诊断消息。</summary>
    private static void Report(string line)
    {
        TestContext.Current.SendDiagnosticMessage(line);
        if (Environment.GetEnvironmentVariable("CRON_REPORT_FILE") is { Length: > 0 } path)
        {
            File.AppendAllText(path, line + "\n", Encoding.UTF8);
        }
    }
}
