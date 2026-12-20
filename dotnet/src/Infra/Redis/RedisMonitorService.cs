using System.Globalization;
using StackExchange.Redis;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Redis;

namespace Yudao.Module.Infra.Redis;

/// <summary>
/// Redis 监控，对应 Java RedisController#getRedisMonitorInfo 与 RedisConvert#build。
/// </summary>
public interface IRedisMonitorService
{
    /// <summary>依次执行 INFO、DBSIZE、INFO commandstats（Spring Data Redis 把 INFO 的文本按 Properties#load 解析），任何一步失败按系统异常。</summary>
    Task<RedisMonitorRespVO> GetRedisMonitorInfoAsync();
}

/// <summary>
/// <see cref="IRedisMonitorService"/> 的实现：经 <see cref="RedisAdminConnection"/> 发往配置的库（DBSIZE 按该库计数）。
/// </summary>
internal sealed class RedisMonitorService(RedisAdminConnection redis) : IRedisMonitorService
{
    public async Task<RedisMonitorRespVO> GetRedisMonitorInfoAsync()
    {
        var db = (await redis.GetAsync().ConfigureAwait(false)).GetDatabase();
        var info = PropertiesUtils.Load(BulkText(await db.ExecuteAsync("INFO").ConfigureAwait(false)));
        var dbSize = (long)await db.ExecuteAsync("DBSIZE").ConfigureAwait(false);
        var stats = PropertiesUtils.Load(BulkText(await db.ExecuteAsync("INFO", "commandstats").ConfigureAwait(false)));
        return new RedisMonitorRespVO
        {
            Info = new RedisProperties(info),
            DbSize = dbSize,
            CommandStats = BuildCommandStats(stats),
        };
    }

    /// <summary>
    /// INFO 的文本。StackExchange.Redis 3.x 默认走 RESP3，INFO 回的是 verbatim string，转成字符串时带 <c>txt:</c> 这样的
    /// 三字符格式前缀，去掉后才是 Redis 的原文（RESP2 下是普通 bulk string，原样）。
    /// </summary>
    internal static string BulkText(RedisResult result)
    {
        var text = (string?)result ?? throw new InvalidOperationException("Redis INFO 没有返回文本");
        return result.Resp3Type == ResultType.VerbatimString ? StripVerbatimFormat(text) : text;
    }

    internal static string StripVerbatimFormat(string text) =>
        text.Length >= 4 && text[3] == ':' ? text[4..] : text;

    /// <summary>
    /// RedisConvert#build：按 Properties 的遍历顺序，command 取键里 <c>cmdstat_</c> 之后的部分（没有时为空串），calls、usec 取值里
    /// <c>calls=</c>、<c>usec=</c> 到其后第一个逗号之间的文本按 Long#valueOf 解析；取不到或不是整数时 NumberFormatException，
    /// 按系统异常。
    /// </summary>
    internal static List<RedisMonitorRespVO.CommandStat> BuildCommandStats(IEnumerable<KeyValuePair<string, string>> stats) =>
        stats.Select(entry => new RedisMonitorRespVO.CommandStat
        {
            Command = SubAfter(entry.Key, "cmdstat_"),
            Calls = LongValueOf(SubBetween(entry.Value, "calls=", ",")),
            Usec = LongValueOf(SubBetween(entry.Value, "usec=", ",")),
        }).ToList();

    /// <summary>
    /// hutool StrUtil#subAfter(str, separator, false)：第一次出现之后的部分，找不到为空串。（hutool 另判「分隔符位于最后一个
    /// 字符」，只对单字符分隔符有意义。）
    /// </summary>
    internal static string SubAfter(string text, string separator)
    {
        var pos = text.IndexOf(separator, StringComparison.Ordinal);
        return pos < 0 ? "" : text[(pos + separator.Length)..];
    }

    /// <summary>hutool StrUtil#subBetween：before 第一次出现之后、到其后第一个 after 之前；任一找不到为 null。</summary>
    internal static string? SubBetween(string text, string before, string after)
    {
        var start = text.IndexOf(before, StringComparison.Ordinal);
        if (start < 0)
        {
            return null;
        }
        var rest = text[(start + before.Length)..];
        var end = rest.IndexOf(after, StringComparison.Ordinal);
        return end < 0 ? null : rest[..end];
    }

    /// <summary>
    /// Long#valueOf(String)：可带 +、- 号的十进制，溢出或含其它字符时 NumberFormatException。Java 的 Character#digit 还接受
    /// 其它文字的数字，Redis 的统计只有 ASCII 数字，不处理。
    /// </summary>
    internal static long LongValueOf(string? text)
    {
        if (text is null)
        {
            throw new FormatException("NumberFormatException: Cannot parse null string: null");
        }
        var digits = text.Length > 0 && (text[0] == '+' || text[0] == '-') ? text[1..] : text;
        if (digits.Length == 0 || !digits.All(char.IsAsciiDigit)
            || !long.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value))
        {
            throw new FormatException("NumberFormatException: For input string: \"" + text + "\"");
        }
        return value;
    }
}
