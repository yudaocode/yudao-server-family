using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.Sms;

/// <summary>Hutool 读到的 JSON 值的类型。</summary>
internal enum HutoolKind
{
    Null,
    Bool,
    String,

    /// <summary>Integer 或 Long：文本是十进制。</summary>
    Int,

    /// <summary>BigDecimal：文本是 JSON 里的数字。</summary>
    Decimal,

    /// <summary>已按 Hutool 写出规则渲染的数字文本（来自 Java Double），只用于写出。</summary>
    Raw,
    Object,
    Array,
}

/// <summary>
/// Hutool 5.8.48 的 JSONObject / JSONArray：读取（JSONUtil.parseObj、parseArray）、写出（toString、toJsonStr）与取值转换（getStr、
/// getBool、getInt、getLong、getLocalDateTime、getJSONObject、getJSONArray）。规则与用例取自 Go <c>system/sms/javamap.go</c>，Go 已对照
/// Hutool 实跑。只接受标准 JSON：Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律按解析失败处理；文本后面多余的内容与
/// Hutool 一样被忽略。对象保持键的出现顺序，重复的键保留第一次的位置、取最后的值。
/// </summary>
internal sealed partial class HutoolValue
{
    private const int MaxDepth = 1000;

    /// <summary>数字文本的长度上限，更长的不按 BigDecimal 处理（回调接口不需要登录，避免超长数字拖慢解析）。</summary>
    private const int MaxNumberText = 4096;

    /// <summary>写成不带指数的文本时允许的小数位数 / 补零个数，超出时退回 BigDecimal#toString（Java 会写出巨大的文本）。</summary>
    private const long MaxPlainScale = 100_000;

    /// <summary>BooleanUtil.TRUE_SET。</summary>
    private static readonly HashSet<string> TrueSet = new(StringComparer.Ordinal)
    {
        "true", "yes", "y", "t", "ok", "1", "on", "是", "对", "真", "對", "√",
    };

    private readonly List<string> _keys = [];
    private readonly List<HutoolValue> _items = [];

    private HutoolValue(HutoolKind kind, string text = "", bool boolValue = false)
    {
        Kind = kind;
        Text = text;
        BoolValue = boolValue;
    }

    public static HutoolValue Null { get; } = new(HutoolKind.Null);

    public HutoolKind Kind { get; }

    private string Text { get; }

    private bool BoolValue { get; }

    public IReadOnlyList<HutoolValue> Items => _items;

    public static HutoolValue EmptyObject() => new(HutoolKind.Object);

    // ---------- 读取 ----------

    /// <summary>
    /// JSONUtil.parseObj(text)（asArray 为 false）或 JSONUtil.parseArray(text)。解析对象时保留 null 成员；解析数组时丢弃 null 成员与
    /// null 元素（Hutool 此时按忽略 null 创建）。
    /// </summary>
    public static HutoolValue Parse(string text, bool asArray)
    {
        text = HutoolTrim(text);
        var want = asArray ? '[' : '{';
        if (text.Length == 0 || text[0] != want)
        {
            throw JavaException.Json(asArray ? "A JSONArray text must start with '['" : "A JSONObject text must begin with '{'");
        }
        try
        {
            var reader = new Utf8JsonReader(Encoding.UTF8.GetBytes(text), new JsonReaderOptions
            {
                CommentHandling = JsonCommentHandling.Disallow,
                MaxDepth = MaxDepth,
                AllowMultipleValues = true,
            });
            if (!reader.Read())
            {
                throw new JsonException();
            }
            return ReadValue(ref reader, asArray);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw JavaException.Json("JSON 格式不正确");
        }
    }

    private static HutoolValue ReadValue(ref Utf8JsonReader reader, bool dropNull)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.Null:
                return Null;
            case JsonTokenType.True:
                return new HutoolValue(HutoolKind.Bool, boolValue: true);
            case JsonTokenType.False:
                return new HutoolValue(HutoolKind.Bool, boolValue: false);
            case JsonTokenType.String:
                return new HutoolValue(HutoolKind.String, reader.GetString()!);
            case JsonTokenType.Number:
                return ClassifyNumber(Encoding.UTF8.GetString(reader.ValueSpan));
            case JsonTokenType.StartObject:
                var map = new HutoolValue(HutoolKind.Object);
                var index = new Dictionary<string, int>(StringComparer.Ordinal);
                while (Next(ref reader) != JsonTokenType.EndObject)
                {
                    var key = reader.GetString()!;
                    Next(ref reader);
                    var item = ReadValue(ref reader, dropNull);
                    if (index.TryGetValue(key, out var at))
                    {
                        map._items[at] = item;
                        continue;
                    }
                    index[key] = map._keys.Count;
                    map._keys.Add(key);
                    map._items.Add(item);
                }
                return dropNull ? map.WithoutNullMembers() : map;
            case JsonTokenType.StartArray:
                var array = new HutoolValue(HutoolKind.Array);
                while (Next(ref reader) != JsonTokenType.EndArray)
                {
                    var item = ReadValue(ref reader, dropNull);
                    if (!(dropNull && item.Kind == HutoolKind.Null))
                    {
                        array._items.Add(item);
                    }
                }
                return array;
            default:
                throw new JsonException();
        }
    }

    private static JsonTokenType Next(ref Utf8JsonReader reader) => reader.Read() ? reader.TokenType : throw new JsonException();

    private HutoolValue WithoutNullMembers()
    {
        var kept = new HutoolValue(HutoolKind.Object);
        for (var i = 0; i < _keys.Count; i++)
        {
            if (_items[i].Kind != HutoolKind.Null)
            {
                kept._keys.Add(_keys[i]);
                kept._items.Add(_items[i]);
            }
        }
        return kept;
    }

    /// <summary>
    /// Hutool JSONTokener 对数字的归类：没有小数点与指数的按 Integer、Long；超出 Long 与 <c>-0</c> 是字符串；其余是 BigDecimal。
    /// </summary>
    private static HutoolValue ClassifyNumber(string text)
    {
        if (text.AsSpan().IndexOfAny(".eE") >= 0)
        {
            return new HutoolValue(HutoolKind.Decimal, text);
        }
        if (text != "-0" && long.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value))
        {
            return new HutoolValue(HutoolKind.Int, value.ToString(CultureInfo.InvariantCulture));
        }
        return new HutoolValue(HutoolKind.String, text);
    }

    /// <summary>
    /// 把 Jackson 读到的 Object 换成 Hutool 写出时的值：Double 按 NumberUtil.toStr 去掉末尾的 0，非有限值在 Hutool 里抛 JSONException。
    /// </summary>
    public static HutoolValue FromJava(JsonValue value)
    {
        switch (value.Kind)
        {
            case JsonKind.Null:
                return Null;
            case JsonKind.Bool:
                return new HutoolValue(HutoolKind.Bool, boolValue: value.Bool == true);
            case JsonKind.String:
                return new HutoolValue(HutoolKind.String, value.Text!);
            case JsonKind.Int or JsonKind.Long or JsonKind.BigInt:
                return new HutoolValue(HutoolKind.Int, value.ToJavaString());
            case JsonKind.Double:
                var text = value.ToJavaString();
                if (!double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var number) || !double.IsFinite(number))
                {
                    throw JavaException.Json("JSON does not allow non-finite numbers.");
                }
                if (text.Contains('.', StringComparison.Ordinal) && text.AsSpan().IndexOfAny("eE") < 0)
                {
                    text = text.TrimEnd('0');
                    if (text.EndsWith('.'))
                    {
                        text = text[..^1];
                    }
                }
                return new HutoolValue(HutoolKind.Raw, text);
            case JsonKind.Object:
                var map = new HutoolValue(HutoolKind.Object);
                for (var i = 0; i < value.Keys.Count; i++)
                {
                    map._keys.Add(value.Keys[i]);
                    map._items.Add(FromJava(value.Items[i]));
                }
                return map;
            default:
                var array = new HutoolValue(HutoolKind.Array);
                foreach (var item in value.Items)
                {
                    array._items.Add(FromJava(item));
                }
                return array;
        }
    }

    // ---------- 写出 ----------

    /// <summary>
    /// JSONUtil.quote：只转义 <c>"</c>、<c>\</c>、\b \t \n \f \r，以及 U+0000–U+001F、U+0080–U+00A0、U+2000–U+2010、U+2028–U+202F、
    /// U+2066–U+206F（\u 加小写十六进制）；<c>/</c> 与 U+007F 不转义，增补平面的字符原样。
    /// </summary>
    public static void Quote(StringBuilder builder, string text)
    {
        builder.Append('"');
        foreach (var c in text)
        {
            switch (c)
            {
                case '\\' or '"':
                    builder.Append('\\').Append(c);
                    break;
                case '\b':
                    builder.Append("\\b");
                    break;
                case '\t':
                    builder.Append("\\t");
                    break;
                case '\n':
                    builder.Append("\\n");
                    break;
                case '\f':
                    builder.Append("\\f");
                    break;
                case '\r':
                    builder.Append("\\r");
                    break;
                case < ' ' or (>= '\u0080' and <= '\u00a0') or (>= '\u2000' and <= '\u2010') or (>= '\u2028' and <= '\u202f')
                    or (>= '\u2066' and <= '\u206f'):
                    builder.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                    break;
                default:
                    builder.Append(c);
                    break;
            }
        }
        builder.Append('"');
    }

    public static string QuoteString(string text)
    {
        var builder = new StringBuilder(text.Length + 2);
        Quote(builder, text);
        return builder.ToString();
    }

    /// <summary>
    /// JSONObject / JSONArray#toString。ignoreNull 为 true 时跳过 null 成员与 null 元素（toJsonStr 的默认配置），false 时写出 null
    /// （从文本解析出来的对象）。
    /// </summary>
    public void WriteHutool(StringBuilder builder, bool ignoreNull)
    {
        switch (Kind)
        {
            case HutoolKind.Null:
                builder.Append("null");
                break;
            case HutoolKind.Bool:
                builder.Append(BoolValue ? "true" : "false");
                break;
            case HutoolKind.String:
                Quote(builder, Text);
                break;
            case HutoolKind.Int or HutoolKind.Raw:
                builder.Append(Text);
                break;
            case HutoolKind.Decimal:
                builder.Append(BigDec.TryParse(Text, out var decimalValue) ? decimalValue.StrippedPlain() : Text);
                break;
            case HutoolKind.Object:
                builder.Append('{');
                var first = true;
                for (var i = 0; i < _keys.Count; i++)
                {
                    if (ignoreNull && _items[i].Kind == HutoolKind.Null)
                    {
                        continue;
                    }
                    if (!first)
                    {
                        builder.Append(',');
                    }
                    first = false;
                    Quote(builder, _keys[i]);
                    builder.Append(':');
                    _items[i].WriteHutool(builder, ignoreNull);
                }
                builder.Append('}');
                break;
            case HutoolKind.Array:
                builder.Append('[');
                var firstItem = true;
                foreach (var item in _items)
                {
                    if (ignoreNull && item.Kind == HutoolKind.Null)
                    {
                        continue;
                    }
                    if (!firstItem)
                    {
                        builder.Append(',');
                    }
                    firstItem = false;
                    item.WriteHutool(builder, ignoreNull);
                }
                builder.Append(']');
                break;
        }
    }

    public string ToHutoolString(bool ignoreNull)
    {
        var builder = new StringBuilder();
        WriteHutool(builder, ignoreNull);
        return builder.ToString();
    }

    // ---------- 取值 ----------

    /// <summary>JSONObject#get(key)：不是对象或没有该键时为 null（Java null）；键存在而值为 JSON null 时是 <see cref="Null"/>。</summary>
    public HutoolValue? Get(string key)
    {
        if (Kind != HutoolKind.Object)
        {
            return null;
        }
        var index = _keys.IndexOf(key);
        return index < 0 ? null : _items[index];
    }

    public bool ContainsKey(string key) => Get(key) is not null;

    /// <summary>JSONObject#getStr / Convert.toStr：null 为 null，对象与数组是 Hutool 的 JSON 文本（保留 null 成员）。</summary>
    public string? Str() => Kind switch
    {
        HutoolKind.Null => null,
        HutoolKind.Bool => BoolValue ? "true" : "false",
        HutoolKind.String or HutoolKind.Int or HutoolKind.Raw => Text,
        HutoolKind.Decimal => BigDec.TryParse(Text, out var value) ? value.JavaString() : Text,
        _ => ToHutoolString(false),
    };

    /// <summary>对象里某个键的 getStr，缺少键为 null。</summary>
    public string? StrOf(string key) => Get(key)?.Str();

    /// <summary>
    /// Convert.toBool(value, null)：null 为 null；数字不为 0 即真；其余按文本（去空白、转小写）是否在 TRUE_SET 内，不在时为假（不是 null）。
    /// </summary>
    public bool? Boolean() => Kind switch
    {
        HutoolKind.Null => null,
        HutoolKind.Bool => BoolValue,
        HutoolKind.Int => Text != "0",
        HutoolKind.Decimal => double.TryParse(Text, NumberStyles.Float, CultureInfo.InvariantCulture, out var number) && number != 0,
        _ => TrueSet.Contains(HutoolTrim(Str()!).ToLowerInvariant()),
    };

    public bool? BoolOf(string key) => Get(key)?.Boolean();

    /// <summary>JSONObject#getLong：无法转换为 null；数字取 longValue，布尔为 1 或 0，文本见 <see cref="StringToInteger"/>。</summary>
    public long? Long()
    {
        BigInteger value;
        switch (Kind)
        {
            case HutoolKind.Bool:
                value = BoolValue ? BigInteger.One : BigInteger.Zero;
                break;
            case HutoolKind.Int:
                value = BigInteger.Parse(Text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
                break;
            case HutoolKind.Decimal:
                if (!BigDec.TryParse(Text, out var decimalValue))
                {
                    return null;
                }
                value = decimalValue.Truncated();
                break;
            case HutoolKind.String:
                if (StringToInteger(Text) is not { } parsed)
                {
                    return null;
                }
                value = parsed;
                break;
            default:
                return null;
        }
        return WrapInt64(value);
    }

    public long? LongOf(string key) => Get(key)?.Long();

    /// <summary>JSONObject#getInt：同 <see cref="Long"/>，再取低 32 位。</summary>
    public int? Integer() => Long() is { } value ? unchecked((int)value) : null;

    /// <summary>
    /// JSONObject#getLocalDateTime(key, null)：数字按毫秒时间戳，文本按 <see cref="ParseDate"/>；无法转换为 null。结果是 zone 的墙上时间。
    /// </summary>
    public DateTime? LocalDateTime(TimeZoneInfo zone, DateTime nowInZone)
    {
        switch (Kind)
        {
            case HutoolKind.Int or HutoolKind.Decimal:
                return Long() is { } millis ? FromEpochMilli(millis, zone) : null;
            case HutoolKind.String or HutoolKind.Bool:
                return ParseDate(Str()!, zone, nowInZone);
            default:
                return null;
        }
    }

    public DateTime? LocalDateTimeOf(string key, TimeZoneInfo zone, DateTime nowInZone) => Get(key)?.LocalDateTime(zone, nowInZone);

    /// <summary>
    /// JSONObject#getJSONObject(key) 与 JSONArray#getJSONObject(i) 对值的转换：null 为 null，对象原样，文本按 JSON 对象解析，数字与布尔是
    /// 空对象，数组抛 ClassCastException。
    /// </summary>
    public HutoolValue? AsObject() => Kind switch
    {
        HutoolKind.Null => null,
        HutoolKind.Object => this,
        HutoolKind.String => Parse(Text, false),
        HutoolKind.Array => throw JavaException.ClassCast("cn.hutool.json.JSONArray"),
        _ => EmptyObject(),
    };

    /// <summary>
    /// JSONObject#getJSONArray(key) 对值的转换：null 为 null，数组原样，文本按 JSON 数组解析，对象抛 ClassCastException，数字与布尔抛
    /// JSONException。
    /// </summary>
    public HutoolValue? AsArray() => Kind switch
    {
        HutoolKind.Null => null,
        HutoolKind.Array => this,
        HutoolKind.String => Parse(Text, true),
        HutoolKind.Object => throw new JavaException("ClassCastException",
            "class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray"),
        _ => throw JavaException.Json("JSONArray initial value should be a string or collection or array."),
    };

    /// <summary>JSONArray#getJSONObject(i)：越界与 null 元素都是 null。</summary>
    public HutoolValue? ObjectAt(int index) =>
        Kind != HutoolKind.Array || index < 0 || index >= _items.Count ? null : _items[index].AsObject();

    /// <summary>JSONObject#getJSONObject(key)：缺少键与 null 为 null。</summary>
    public HutoolValue? ObjectOf(string key) => Get(key)?.AsObject();

    /// <summary>JSONObject#getJSONArray(key)：缺少键与 null 为 null。</summary>
    public HutoolValue? ArrayOf(string key) => Get(key)?.AsArray();

    /// <summary>值在 Hutool 里的 Java 类名（只用于异常消息）。</summary>
    public string JavaClassName => Kind switch
    {
        HutoolKind.Null => "cn.hutool.json.JSONNull",
        HutoolKind.Bool => "java.lang.Boolean",
        HutoolKind.String => "java.lang.String",
        HutoolKind.Int => "java.lang.Integer",
        HutoolKind.Decimal => "java.math.BigDecimal",
        HutoolKind.Array => "cn.hutool.json.JSONArray",
        _ => "cn.hutool.json.JSONObject",
    };

    // ---------- 数字 ----------

    /// <summary>
    /// NumberUtil.parseInt / parseLong 的常见路径：去空白后取开头的数字（可带正负号与小数部分，小数向零取整），后面的内容忽略；以 0x
    /// 开头按十六进制；没有数字为 null。Hutool 另外接受千分位逗号、指数等写法，这里不支持。
    /// </summary>
    internal static BigInteger? StringToInteger(string text)
    {
        text = HutoolTrim(text);
        if (text.Length == 0 || text.Length > MaxNumberText)
        {
            return null;
        }
        var negative = false;
        var body = text;
        if (body[0] is '-' or '+')
        {
            negative = body[0] == '-';
            body = body[1..];
        }
        if (body.Length > 2 && body[0] == '0' && body[1] is 'x' or 'X')
        {
            var hex = body[2..];
            if (!hex.All(char.IsAsciiHexDigit))
            {
                return null;
            }
            var parsed = BigInteger.Parse("0" + hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
            return negative ? -parsed : parsed;
        }
        var end = 0;
        while (end < body.Length && char.IsAsciiDigit(body[end]))
        {
            end++;
        }
        if (end == 0)
        {
            return null;
        }
        var value = BigInteger.Parse(body[..end], CultureInfo.InvariantCulture);
        return negative ? -value : value;
    }

    /// <summary>Number#longValue：取低 64 位。</summary>
    internal static long WrapInt64(BigInteger value) => unchecked((long)(ulong)(value & ulong.MaxValue));

    // ---------- Hutool Convert.toLocalDateTime ----------
    // 下面两个正则里 Hutool 的未转义 "." 在 Java 默认模式下不匹配 \n、\r、\u0085、\u2028、\u2029，.NET 的 "." 只排除 \n，所以写成显式字符类。

    [GeneratedRegex(@"\A[0-9]{1,2}:[0-9]{1,2}(:[0-9]{1,2})?\z", RegexOptions.CultureInvariant)]
    private static partial Regex TimePattern();

    [GeneratedRegex(@"\A[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}([\t\n\f\r ][0-9]{1,2}:[0-9]{1,2}(:[0-9]{1,2})?([^\n\r\u0085\u2028\u2029][0-9]{1,6})?)?\z", RegexOptions.CultureInvariant)]
    private static partial Regex NormPattern();

    [GeneratedRegex(@"\A([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})T([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2}))?(?:\.([0-9]{1,6}))?", RegexOptions.CultureInvariant)]
    private static partial Regex IsoPattern();

    [GeneratedRegex(@"\A([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})(?:[\t\n\f\r ]([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2}))?(?:[^\n\r\u0085\u2028\u2029]([0-9]{1,6}))?)?", RegexOptions.CultureInvariant)]
    private static partial Regex NormParts();

    private static int AtoiLoose(string text) => int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var value) ? value : 0;

    /// <summary>
    /// DateUtil.parse(CharSequence) 再取系统时区的墙上时间。字符串里的时区偏移与 <c>Z</c> 被忽略，只取墙上时间（实测 Hutool 如此）；
    /// 月、日、时等越界时与 Java 的宽松历法一样向后进位。支持：纯数字（yyyyMMddHHmmss、yyyyMMddHHmmssSSS、yyyyMMdd、HHmmss、13 位毫秒
    /// 时间戳）、HH:mm(:ss)、带 T 的 ISO 形式、yyyy-MM-dd[ HH:mm[:ss[.SSS]]] 及其 <c>/</c> <c>.</c> 年月日时分秒写法；RFC 2822 等其它写法
    /// 按无法解析处理（Java 会解析）。结果超出 .NET 的年份范围时同样按无法解析。
    /// </summary>
    internal static DateTime? ParseDate(string text, TimeZoneInfo zone, DateTime nowInZone)
    {
        text = HutoolTrim(text).Replace("日", "", StringComparison.Ordinal).Replace("秒", "", StringComparison.Ordinal);
        if (text.Length == 0)
        {
            return null;
        }
        if (text.All(char.IsAsciiDigit))
        {
            return text.Length switch
            {
                14 => Date(AtoiLoose(text[..4]), AtoiLoose(text[4..6]), AtoiLoose(text[6..8]), AtoiLoose(text[8..10]), AtoiLoose(text[10..12]),
                    AtoiLoose(text[12..14]), 0),
                17 => Date(AtoiLoose(text[..4]), AtoiLoose(text[4..6]), AtoiLoose(text[6..8]), AtoiLoose(text[8..10]), AtoiLoose(text[10..12]),
                    AtoiLoose(text[12..14]), AtoiLoose(text[14..17])),
                8 => Date(AtoiLoose(text[..4]), AtoiLoose(text[4..6]), AtoiLoose(text[6..8]), 0, 0, 0, 0),
                6 => Date(1970, 1, 1, AtoiLoose(text[..2]), AtoiLoose(text[2..4]), AtoiLoose(text[4..6]), 0),
                13 => FromEpochMilli(long.Parse(text, CultureInfo.InvariantCulture), zone),
                _ => null,
            };
        }
        if (TimePattern().IsMatch(text))
        {
            var parts = text.Split(':');
            return Date(nowInZone.Year, nowInZone.Month, nowInZone.Day, AtoiLoose(parts[0]), AtoiLoose(parts[1]),
                parts.Length == 3 ? AtoiLoose(parts[2]) : 0, 0);
        }
        if (text.Contains('T', StringComparison.Ordinal))
        {
            var iso = IsoPattern().Match(text);
            // 毫秒位按数值读取，位数多时进位（".123456Z" 是 123456 毫秒）
            return iso.Success
                ? Date(AtoiLoose(iso.Groups[1].Value), AtoiLoose(iso.Groups[2].Value), AtoiLoose(iso.Groups[3].Value), AtoiLoose(iso.Groups[4].Value),
                    AtoiLoose(iso.Groups[5].Value), AtoiLoose(iso.Groups[6].Value), AtoiLoose(iso.Groups[7].Value))
                : null;
        }
        // normalize：日期与时间只能各一段
        var fields = text.Split(' ').Select(HutoolTrim).Where(field => field.Length > 0).ToList();
        if (fields.Count is < 1 or > 2)
        {
            return null;
        }
        var normalized = fields[0].Replace('/', '-').Replace('.', '-').Replace('年', '-').Replace('月', '-');
        if (fields.Count == 2)
        {
            var time = fields[1].Replace('时', ':').Replace('分', ':').Replace('秒', ':');
            if (time.EndsWith(':'))
            {
                time = time[..^1];
            }
            normalized += " " + time.Replace(',', '.');
        }
        if (!NormPattern().IsMatch(normalized))
        {
            return null;
        }
        var match = NormParts().Match(normalized);
        if (!match.Success)
        {
            return null;
        }
        var millis = 0;
        var dot = normalized.IndexOf('.', StringComparison.Ordinal);
        if (dot > 0 && normalized.Count(c => c == ':') == 2)
        {
            var fraction = normalized[(dot + 1)..];
            millis = AtoiLoose(fraction.Length > 3 ? fraction[..3] : fraction);
        }
        return Date(AtoiLoose(match.Groups[1].Value), AtoiLoose(match.Groups[2].Value), AtoiLoose(match.Groups[3].Value),
            AtoiLoose(match.Groups[4].Value), AtoiLoose(match.Groups[5].Value), AtoiLoose(match.Groups[6].Value), millis);
    }

    /// <summary>宽松历法：各字段越界时向高位进位（同 Go time.Date 的规范化）。</summary>
    private static DateTime? Date(int year, int month, int day, int hour, int minute, int second, int millis)
    {
        try
        {
            return new DateTime(year, 1, 1, 0, 0, 0, DateTimeKind.Unspecified).AddMonths(month - 1).AddDays(day - 1).AddHours(hour)
                .AddMinutes(minute).AddSeconds(second).AddMilliseconds(millis);
        }
        catch (ArgumentOutOfRangeException)
        {
            return null;
        }
    }

    private static DateTime? FromEpochMilli(long millis, TimeZoneInfo zone)
    {
        if (millis < DateTimeOffset.MinValue.ToUnixTimeMilliseconds() || millis > DateTimeOffset.MaxValue.ToUnixTimeMilliseconds())
        {
            return null;
        }
        var utc = DateTimeOffset.FromUnixTimeMilliseconds(millis).UtcDateTime;
        try
        {
            return DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(utc, zone), DateTimeKind.Unspecified);
        }
        catch (ArgumentException)
        {
            return null;
        }
    }

    /// <summary>Hutool StrUtil.trim：去掉首尾的 CharUtil.isBlankChar。</summary>
    internal static string HutoolTrim(string text)
    {
        var start = 0;
        var end = text.Length;
        while (start < end && StringUtils.IsBlankChar(text[start]))
        {
            start++;
        }
        while (end > start && StringUtils.IsBlankChar(text[end - 1]))
        {
            end--;
        }
        return text[start..end];
    }
}

/// <summary>java.math.BigDecimal：unscaled × 10^-scale。</summary>
internal readonly partial record struct BigDec(BigInteger Unscaled, long Scale)
{
    private const int MaxNumberText = 4096;
    private const long MaxPlainScale = 100_000;

    [GeneratedRegex(@"\A(-?)([0-9]+)(?:\.([0-9]+))?(?:[eE]([+-]?[0-9]+))?\z", RegexOptions.CultureInvariant)]
    private static partial Regex DecimalPattern();

    public static bool TryParse(string text, out BigDec value)
    {
        value = default;
        if (text.Length > MaxNumberText)
        {
            return false;
        }
        var match = DecimalPattern().Match(text);
        if (!match.Success)
        {
            return false;
        }
        var fraction = match.Groups[3].Value;
        var unscaled = BigInteger.Parse(match.Groups[2].Value + fraction, CultureInfo.InvariantCulture);
        if (match.Groups[1].Value == "-")
        {
            unscaled = -unscaled;
        }
        long scale = fraction.Length;
        if (match.Groups[4].Success)
        {
            if (!long.TryParse(match.Groups[4].Value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var exponent)
                || exponent > int.MaxValue || exponent < -int.MaxValue)
            {
                return false;
            }
            scale -= exponent;
        }
        value = new BigDec(unscaled, scale);
        return true;
    }

    /// <summary>BigDecimal#toString。</summary>
    public string JavaString()
    {
        var digits = BigInteger.Abs(Unscaled).ToString(CultureInfo.InvariantCulture);
        var sign = Unscaled.Sign < 0 ? "-" : "";
        if (Scale == 0)
        {
            return sign + digits;
        }
        var adjusted = -Scale + (digits.Length - 1);
        if (Scale > 0 && adjusted >= -6)
        {
            var pad = Scale - digits.Length;
            return pad >= 0
                ? sign + "0." + new string('0', (int)pad) + digits
                : sign + digits[..(int)(digits.Length - Scale)] + "." + digits[(int)(digits.Length - Scale)..];
        }
        var text = digits[..1];
        if (digits.Length > 1)
        {
            text += "." + digits[1..];
        }
        return sign + text + "E" + (adjusted >= 0 ? "+" : "") + adjusted.ToString(CultureInfo.InvariantCulture);
    }

    /// <summary>NumberUtil.toStr(BigDecimal, true)：stripTrailingZeros().toPlainString()。</summary>
    public string StrippedPlain()
    {
        if (Unscaled.IsZero)
        {
            return "0";
        }
        var sign = Unscaled.Sign < 0 ? "-" : "";
        var all = BigInteger.Abs(Unscaled).ToString(CultureInfo.InvariantCulture);
        var digits = all.TrimEnd('0');
        var scale = Scale - (all.Length - digits.Length);
        if (scale > MaxPlainScale || -scale > MaxPlainScale)
        {
            return JavaString();
        }
        if (scale <= 0)
        {
            return sign + digits + new string('0', (int)-scale);
        }
        if (scale >= digits.Length)
        {
            return sign + "0." + new string('0', (int)(scale - digits.Length)) + digits;
        }
        return sign + digits[..(int)(digits.Length - scale)] + "." + digits[(int)(digits.Length - scale)..];
    }

    /// <summary>Number#longValue 之前的整数部分：小数向零取整。</summary>
    public BigInteger Truncated()
    {
        if (Scale > 0)
        {
            return Scale > 5000 ? BigInteger.Zero : BigInteger.Divide(Unscaled, BigInteger.Pow(10, (int)Scale));
        }
        if (Scale < 0)
        {
            // 乘以 10^k，k 不小于 64 时低 64 位恒为 0
            return -Scale >= 64 ? BigInteger.Zero : Unscaled * BigInteger.Pow(10, (int)-Scale);
        }
        return Unscaled;
    }
}
