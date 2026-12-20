using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.Sms;

/// <summary>
/// 带 Java 异常类名的错误，<see cref="RootCauseMessage"/> 为 ExceptionUtil.getRootCauseMessage 的「类名: 消息」。用于 Java 里由
/// Assert、switch default、JDK 解析等抛出、文案确定的异常（规则与文案取自 Go <c>system/sms/types.go</c>）。
/// </summary>
#pragma warning disable CA1032, CA1064 // 只在本模块内抛出与捕获，不需要标准构造函数
internal sealed class JavaException(string javaClass, string message) : Exception(message)
#pragma warning restore CA1032, CA1064
{
    public string JavaClass { get; } = javaClass;

    public string RootCauseMessage => JavaClass + ": " + Message;

    public static JavaException IllegalArgument(string message) => new("IllegalArgumentException", message);

    /// <summary>JDK 17 空指针的详细消息，只给出能确定的调用点。</summary>
    public static JavaException NullPointer(string message) => new("NullPointerException", message);

    public static JavaException Json(string message) => new("JSONException", message);

    public static JavaException NumberFormat(string message) => new("NumberFormatException", message);

    public static JavaException ClassCast(string from) =>
        new("ClassCastException", "class " + from + " cannot be cast to class cn.hutool.json.JSONObject");
}

/// <summary>
/// 请求短信渠道失败：文案按阶段固定，不带请求地址（钉钉的 access_token 在 URL 里）与底层错误链。
/// </summary>
#pragma warning disable CA1032, CA1064 // 只在本模块内抛出与捕获
internal sealed class SmsChannelException(string message, bool timeout = false) : Exception(message)
#pragma warning restore CA1032, CA1064
{
    public bool Timeout { get; } = timeout;

    public static SmsChannelException NotJson() => new("响应不是合法的 JSON");
}

/// <summary>有序的模板参数（Java KeyValue&lt;String, Object&gt;），值是 Jackson 读到的 Map 成员。</summary>
internal sealed record SmsParam(string Key, JavaJsonValue Value);

/// <summary>
/// 渠道客户端用到的 JDK 语义：HashMap 遍历顺序、LinkedHashMap 去重、字符串拆分、URLEncoder、Long/Integer.valueOf 与
/// Instant.parse（规则与用例取自 Go <c>system/sms/javamap.go</c>，Go 已对照 JDK 17 实跑）。
/// </summary>
internal static partial class SmsJava
{
    /// <summary>ExceptionUtil.getRootCauseMessage：Java 异常为「类名: 消息」，渠道请求失败为固定文案，其余只给异常类型名。</summary>
    public static string RootCauseMessage(Exception exception) => exception switch
    {
        JavaException java => java.RootCauseMessage,
        SmsChannelException channel => channel.Message,
        _ => exception.GetType().Name,
    };

    // ---------- java.util.HashMap 的遍历顺序 ----------

    /// <summary>
    /// java.util.HashMap&lt;String, V&gt; 的遍历顺序：初始容量 16、负载因子 0.75，put 在桶尾追加，键已存在时原地替换值，扩容时每个桶
    /// 按原顺序拆成低位、高位两个桶。不实现红黑树化（桶内达到 8 个且容量不小于 64 才会发生，模板参数碰不到）。
    /// </summary>
    public static List<(string Key, T Value)> HashMapOrder<T>(IEnumerable<(string Key, T Value)> items)
    {
        List<HashEntry<T>>?[] table = new List<HashEntry<T>>?[16];
        var threshold = 12;
        var size = 0;
        foreach (var (key, value) in items)
        {
            var hash = Spread(key);
            var bucket = table[hash & (uint)(table.Length - 1)] ??= [];
            var existing = bucket.Find(entry => entry.Key == key);
            if (existing is not null)
            {
                existing.Value = value;
                continue;
            }
            bucket.Add(new HashEntry<T>(key, hash, value));
            if (++size > threshold)
            {
                var resized = new List<HashEntry<T>>?[table.Length * 2];
                foreach (var old in table)
                {
                    foreach (var entry in old ?? [])
                    {
                        (resized[entry.Hash & (uint)(resized.Length - 1)] ??= []).Add(entry);
                    }
                }
                table = resized;
                threshold *= 2;
            }
        }
        var result = new List<(string, T)>(size);
        foreach (var bucket in table)
        {
            foreach (var entry in bucket ?? [])
            {
                result.Add((entry.Key, entry.Value));
            }
        }
        return result;
    }

    /// <summary>Hutool CollStreamUtil.toMap(list, KeyValue::getKey, KeyValue::getValue) 得到的 HashMap 的遍历顺序。</summary>
    public static List<SmsParam> HashMapEntries(IReadOnlyList<SmsParam> parameters) =>
        HashMapOrder(parameters.Select(p => (p.Key, p.Value))).Select(p => new SmsParam(p.Key, p.Value)).ToList();

    /// <summary>yudao MapUtils.convertMap 得到的 LinkedHashMap 的遍历顺序：重复的键保留第一次出现的位置、取最后的值。</summary>
    public static List<SmsParam> LinkedMapEntries(IReadOnlyList<SmsParam> parameters)
    {
        var entries = new List<SmsParam>(parameters.Count);
        var index = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (var parameter in parameters)
        {
            if (index.TryGetValue(parameter.Key, out var at))
            {
                entries[at] = entries[at] with { Value = parameter.Value };
                continue;
            }
            index[parameter.Key] = entries.Count;
            entries.Add(parameter);
        }
        return entries;
    }

    /// <summary>String#hashCode 之后 HashMap#hash 的高位扰动。</summary>
    private static uint Spread(string key)
    {
        uint hash = 0;
        foreach (var c in key)
        {
            hash = unchecked((31 * hash) + c);
        }
        return hash ^ (hash >> 16);
    }

    private sealed class HashEntry<T>(string key, uint hash, T value)
    {
        public string Key { get; } = key;

        public uint Hash { get; } = hash;

        public T Value { get; set; } = value;
    }

    // ---------- JDK 字符串与数字 ----------

    /// <summary>text.split(" ").length：没有空格时为 1（含空串），否则去掉末尾的空串。</summary>
    public static int SplitSpaceLength(string text)
    {
        var parts = text.Split(' ');
        if (parts.Length == 1)
        {
            return 1;
        }
        var length = parts.Length;
        while (length > 0 && parts[length - 1].Length == 0)
        {
            length--;
        }
        return length;
    }

    /// <summary>Hutool StrUtil.subBefore(text, " ", true)。</summary>
    public static string SubBeforeLastSpace(string text)
    {
        var pos = text.LastIndexOf(' ');
        return pos switch
        {
            -1 => text,
            0 => "",
            _ => text[..pos],
        };
    }

    /// <summary>Hutool StrUtil.subAfter(text, " ", true)：没有空格或空格在末尾时为空串。</summary>
    public static string SubAfterLastSpace(string text)
    {
        var pos = text.LastIndexOf(' ');
        return pos == -1 || pos == text.Length - 1 ? "" : text[(pos + 1)..];
    }

    /// <summary>阿里云签名用的编码：表单编码后 <c>+</c>→<c>%20</c>、<c>*</c>→<c>%2A</c>、<c>%7E</c>→<c>~</c>。</summary>
    public static string PercentCode(string text) =>
        StringUtils.UrlEncode(text).Replace("+", "%20", StringComparison.Ordinal).Replace("*", "%2A", StringComparison.Ordinal)
            .Replace("%7E", "~", StringComparison.Ordinal);

    /// <summary>Long.valueOf（bits=64）/ Integer.valueOf（bits=32）的解析与异常文案：text 为 null 对应 Java null。</summary>
    public static long ParseInteger(string? text, int bits)
    {
        if (text is null)
        {
            throw JavaException.NumberFormat("Cannot parse null string");
        }
        return StringUtils.ParseInt(text, bits) ?? throw JavaException.NumberFormat("For input string: \"" + text + "\"");
    }

    // ---------- java.time.Instant#parse ----------

    [GeneratedRegex(@"\A([+-][0-9]{5,10}|[+-]?[0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{0,9}))?([Zz]|[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)\z",
        RegexOptions.CultureInvariant)]
    private static partial Regex InstantPattern();

    /// <summary>
    /// Instant.parse(text) 之后取 UTC 的墙上时间（LocalDateTime.ofInstant(.., UTC)）。text 为 null 对应 Java null（NullPointerException）。
    /// 解析失败的异常消息里的下标只给出 0，Java 会给出实际出错的位置。年份超出 .NET 的 1～9999 时按 DateTimeException（Java 能解析，
    /// 写库时同样失败）。
    /// </summary>
    public static DateTime ParseInstantUtc(string? text)
    {
        if (text is null)
        {
            throw JavaException.NullPointer("text");
        }
        JavaException Fail() => new("DateTimeParseException", "Text '" + text + "' could not be parsed at index 0");
        var match = InstantPattern().Match(text);
        if (!match.Success || !long.TryParse(match.Groups[1].Value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var year)
            || year is > 1_000_000_000 or < -1_000_000_000)
        {
            throw Fail();
        }
        int Part(int group) => int.Parse(match.Groups[group].Value, CultureInfo.InvariantCulture);
        var month = Part(2);
        var day = Part(3);
        var hour = Part(4);
        var minute = Part(5);
        var second = Part(6);
        var fraction = match.Groups[7].Value;
        var nano = fraction.Length == 0 ? 0 : int.Parse(fraction.PadRight(9, '0'), CultureInfo.InvariantCulture);
        if (month is < 1 or > 12 || day < 1 || minute > 59 || second > 60)
        {
            throw Fail();
        }
        // 闰秒 60 按 59 秒处理；24:00:00 是次日零点
        if (second == 60)
        {
            second = 59;
        }
        var extraDay = false;
        if (hour == 24)
        {
            if (minute != 0 || second != 0 || nano != 0)
            {
                throw Fail();
            }
            hour = 0;
            extraDay = true;
        }
        else if (hour > 23)
        {
            throw Fail();
        }
        if (day > MonthLength(year, month))
        {
            throw Fail();
        }
        var offset = 0;
        var zone = match.Groups[8].Value;
        if (zone is not ("Z" or "z"))
        {
            var sign = zone[0] == '-' ? -1 : 1;
            var offsetHour = int.Parse(zone[1..3], CultureInfo.InvariantCulture);
            var offsetMinute = int.Parse(zone[4..6], CultureInfo.InvariantCulture);
            var offsetSecond = zone.Length == 9 ? int.Parse(zone[7..9], CultureInfo.InvariantCulture) : 0;
            if (offsetHour > 18 || offsetMinute > 59 || offsetSecond > 59 || (offsetHour == 18 && (offsetMinute > 0 || offsetSecond > 0)))
            {
                throw Fail();
            }
            offset = sign * ((offsetHour * 3600) + (offsetMinute * 60) + offsetSecond);
        }
        try
        {
            var result = new DateTime((int)year, month, day, hour, minute, second, DateTimeKind.Unspecified).AddTicks(nano / 100);
            if (extraDay)
            {
                result = result.AddDays(1);
            }
            return result.AddSeconds(-offset);
        }
        catch (ArgumentOutOfRangeException)
        {
            throw new JavaException("DateTimeException", "Instant exceeds minimum or maximum instant");
        }
    }

    /// <summary>前推公历的月份天数（java.time 的 IsoChronology，年份可超出 .NET 的范围）。</summary>
    private static int MonthLength(long year, int month) => month switch
    {
        2 => (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 ? 29 : 28,
        4 or 6 or 9 or 11 => 30,
        _ => 31,
    };

    // ---------- Hutool URLDecoder / HttpUtil.decodeParamMap ----------

    /// <summary>
    /// HttpUtil.decodeParamMap(text, UTF_8)：不把 <c>+</c> 当空格，百分号序列非法时原样保留；带 <c>?</c> 时只取其后的部分，纯 URL 为空；
    /// <c>&amp;amp;</c> 当作 <c>&amp;</c>；没有 <c>=</c> 的片段值为 null；键重复时后者覆盖。
    /// </summary>
    public static Dictionary<string, string?> DecodeParamMap(string text)
    {
        var result = new Dictionary<string, string?>(StringComparer.Ordinal);
        if (StringUtils.IsBlank(text))
        {
            return result;
        }
        var question = text.IndexOf('?', StringComparison.Ordinal);
        if (question > -1)
        {
            text = text[(question + 1)..];
            if (StringUtils.IsBlank(text))
            {
                return result;
            }
        }
        else if (text.StartsWith("http://", StringComparison.Ordinal) || text.StartsWith("https://", StringComparison.Ordinal))
        {
            return result;
        }
        void Add(string? name, string value)
        {
            if (name is not null)
            {
                result[PercentDecode(name)] = PercentDecode(value);
            }
            else
            {
                result[PercentDecode(value)] = null;
            }
        }
        string? pending = null;
        var pos = 0;
        var i = 0;
        for (; i < text.Length; i++)
        {
            switch (text[i])
            {
                case '=':
                    if (pending is null)
                    {
                        pending = text[pos..i];
                        pos = i + 1;
                    }
                    break;
                case '&':
                    Add(pending, text[pos..i]);
                    pending = null;
                    if (i + 4 < text.Length && string.CompareOrdinal(text, i + 1, "amp;", 0, 4) == 0)
                    {
                        i += 4;
                    }
                    pos = i + 1;
                    break;
            }
        }
        Add(pending, text[pos..i]);
        return result;
    }

    /// <summary>
    /// Hutool URLDecoder.decode(text, UTF_8, false)：只解 %XX，<c>+</c> 不变，非法序列保持原样；解出的字节按 new String(bytes, UTF_8)
    /// 解码（不完整的多字节序列整体换成一个 U+FFFD）。
    /// </summary>
    public static string PercentDecode(string text)
    {
        if (!text.Contains('%', StringComparison.Ordinal))
        {
            return text;
        }
        var source = Encoding.UTF8.GetBytes(text);
        var data = new List<byte>(source.Length);
        for (var i = 0; i < source.Length; i++)
        {
            if (source[i] == '%' && i + 2 < source.Length)
            {
                var high = Unhex(source[i + 1]);
                var low = Unhex(source[i + 2]);
                if (high >= 0 && low >= 0)
                {
                    data.Add((byte)((high << 4) | low));
                    i += 2;
                    continue;
                }
            }
            data.Add(source[i]);
        }
        return Encoding.UTF8.GetString(data.ToArray());
    }

    private static int Unhex(byte c) => c switch
    {
        >= (byte)'0' and <= (byte)'9' => c - '0',
        >= (byte)'a' and <= (byte)'f' => c - 'a' + 10,
        >= (byte)'A' and <= (byte)'F' => c - 'A' + 10,
        _ => -1,
    };
}
