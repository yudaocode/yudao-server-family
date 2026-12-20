using System.Globalization;
using System.Text;

namespace Yudao.Framework.ApiLog;

/// <summary>
/// 访问日志与错误日志的 request_params（ApiAccessLogFilter#buildApiAccessLog、GlobalExceptionHandler#buildExceptionLog）。
/// </summary>
internal static class ApiLogParams
{
    /// <summary>ApiAccessLogFilter#SANITIZE_KEYS（加家族约定多删的键）：请求参数里一律删除的键。</summary>
    public static readonly string[] DefaultSanitizeKeys =
    [
        "password", "token", "accessToken", "refreshToken", "refresh_token",
        "oldPassword", "newPassword", "secret", "clientSecret", "client_secret",
        "apiKey", "apiSecret", "accessKey", "accessSecret", "privateKey", "privateKeyPassphrase",
    ];

    private static readonly HashSet<string> NormalizedDefaults = [.. DefaultSanitizeKeys.Select(NormalizeKey)];

    /// <summary>
    /// 是否删除这个键（参数表的参数名、JSON 体任意层的字段名）。Java 按原名区分大小写比较；这里做防御性归一（家族取舍，见
    /// dotnet/AGENTS.md 第 13 节）：名字按 <c>[</c>、<c>]</c>、<c>.</c> 拆段（Spring 绑定的 <c>password[]</c>、<c>password[0]</c>、
    /// <c>user.password</c>、<c>user[password]</c> 别名），每段去掉 <c>_</c>、<c>-</c> 与空白并转大写，任何一段命中默认键或处理器的
    /// sanitizeKeys（同样归一）就删除。只会比 Java 多删，不会少删。
    /// </summary>
    public static bool IsSanitizeKey(string key, string[]? extra)
    {
        foreach (var segment in key.Split(['[', ']', '.'], StringSplitOptions.RemoveEmptyEntries))
        {
            var normalized = NormalizeKey(segment);
            if (normalized.Length == 0)
            {
                continue;
            }
            if (NormalizedDefaults.Contains(normalized) || (extra is not null && extra.Any(item => NormalizeKey(item) == normalized)))
            {
                return true;
            }
        }
        return false;
    }

    internal static string NormalizeKey(string key) =>
        string.Concat(key.Where(c => c != '_' && c != '-' && !char.IsWhiteSpace(c))).ToUpperInvariant();

    /// <summary>
    /// 访问日志：<c>{"query":&lt;参数表 JSON 的字符串或 null&gt;,"body":&lt;脱敏后 JSON 的字符串或 null&gt;}</c>。
    /// body 是 JSON 请求的请求体（非 JSON 请求为 null）。
    /// </summary>
    public static string AccessRequestParams(ParamMap parameters, byte[]? body, string[]? extra)
    {
        var query = parameters.IsEmpty ? "null" : JavaJsonText.Quote(parameters.ToJson(extra));
        return "{\"query\":" + query + ",\"body\":" + BodyJson(body, extra) + "}";
    }

    /// <summary>错误日志：query 是 JSON 对象（没有参数时为 <c>{}</c>），body 同访问日志。</summary>
    public static string ErrorRequestParams(ParamMap parameters, byte[]? body, string[]? extra) =>
        "{\"query\":" + parameters.ToJson(extra) + ",\"body\":" + BodyJson(body, extra) + "}";

    private static string BodyJson(byte[]? body, string[]? extra) =>
        JacksonSanitizer.Sanitize(body, extra) is { } sanitized ? JavaJsonText.Quote(sanitized) : "null";
}

/// <summary>
/// hutool JakartaServletUtil#getParamMap 得到的 HashMap&lt;String, String&gt;：多值用逗号连接，遍历顺序按 Java HashMap
/// （String#hashCode 扰动后的桶序，同桶按插入顺序；同桶超过 8 个转红黑树的情况不模拟）。
/// </summary>
internal sealed class ParamMap
{
    private readonly List<string> _names;
    private readonly Dictionary<string, string> _values;

    /// <param name="parameters">按名字在 Servlet 参数表里首次出现的顺序排列（查询串在前，再接表单体参数）。</param>
    public ParamMap(IEnumerable<(string Name, IReadOnlyList<string> Values)> parameters)
    {
        _names = [];
        _values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var (name, values) in parameters)
        {
            if (!_values.ContainsKey(name))
            {
                _names.Add(name);
            }
            _values[name] = string.Join(',', values);
        }
        _names = JavaHashMapOrder(_names);
    }

    public static ParamMap Empty { get; } = new([]);

    /// <summary>参数表为空（删除敏感键之前判断，与 CollUtil.isEmpty 一致）。</summary>
    public bool IsEmpty => _names.Count == 0;

    /// <summary>Jackson 输出的 JSON 对象（MapUtil.removeAny 删除敏感键后）。</summary>
    public string ToJson(string[]? extra)
    {
        var builder = new StringBuilder("{");
        var first = true;
        foreach (var name in _names)
        {
            if (ApiLogParams.IsSanitizeKey(name, extra))
            {
                continue;
            }
            if (!first)
            {
                builder.Append(',');
            }
            first = false;
            JavaJsonText.Write(builder, name);
            builder.Append(':');
            JavaJsonText.Write(builder, _values[name]);
        }
        return builder.Append('}').ToString();
    }

    /// <summary>
    /// Java HashMap 的遍历顺序：容量从 16 起按负载因子 0.75 翻倍，桶号是 hashCode 扰动（h ^ h&gt;&gt;&gt;16）后取低位，
    /// 同桶内按插入顺序（扩容拆分保持相对顺序）。
    /// </summary>
    internal static List<string> JavaHashMapOrder(List<string> names)
    {
        var capacity = 16;
        while (names.Count > capacity * 3 / 4)
        {
            capacity *= 2;
        }
        var mask = (uint)(capacity - 1);
        return [.. names.Select((name, index) => (name, index, bucket: Bucket(name, mask)))
            .OrderBy(item => item.bucket).ThenBy(item => item.index).Select(item => item.name)];
    }

    private static uint Bucket(string name, uint mask)
    {
        var h = JavaStringHash(name);
        return (h ^ (h >> 16)) & mask;
    }

    /// <summary>Java String#hashCode：按 UTF-16 码元 h = 31*h + c。</summary>
    internal static uint JavaStringHash(string text)
    {
        uint h = 0;
        foreach (var c in text)
        {
            h = unchecked((31 * h) + c);
        }
        return h;
    }
}

/// <summary>
/// Jackson 默认配置的 JSON 文本输出：字符串转义与 Double#toString。API 日志的请求体格式化与 Infra 文件配置的 JSON 共用。
/// </summary>
public static class JavaJsonText
{
    private const string UpperHex = "0123456789ABCDEF";

    public static string Quote(string text)
    {
        var builder = new StringBuilder(text.Length + 2);
        Write(builder, text);
        return builder.ToString();
    }

    /// <summary>
    /// Jackson WriterBasedJsonGenerator 的字符串转义：只转义 "、\ 与小于 0x20 的控制字符（\b \t \n \f \r，其余 \u00XX 大写
    /// 十六进制），其它字符原样；落单的代理项按 UTF-8 写库时的结果记为 ?。
    /// </summary>
    public static void Write(StringBuilder builder, string text)
    {
        builder.Append('"');
        foreach (var c in ApiLogBounds.JavaUtf16(text))
        {
            switch (c)
            {
                case '"' or '\\':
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
                case < ' ':
                    builder.Append("\\u00").Append(UpperHex[c >> 4]).Append(UpperHex[c & 0xF]);
                    break;
                default:
                    builder.Append(c);
                    break;
            }
        }
        builder.Append('"');
    }

    /// <summary>
    /// Java Double#toString：10^-3 &lt;= |d| &lt; 10^7 用定点小数（至少一位小数），否则 <c>d.dddE±n</c>；数字取能还原该 double 的
    /// 最短十进制（至少两位有效数字能还原时取两位，如 4.9E-324）。JDK 17 FloatingDecimal 个别值不是最短（如 1e23），与 Go 相同的差异。
    /// </summary>
    public static string DoubleString(double value)
    {
        if (double.IsNaN(value))
        {
            return "NaN";
        }
        if (double.IsInfinity(value))
        {
            return value > 0 ? "Infinity" : "-Infinity";
        }
        if (value == 0)
        {
            return double.IsNegative(value) ? "-0.0" : "0.0";
        }
        var sign = value < 0 ? "-" : "";
        value = Math.Abs(value);
        var (digits, exponent) = Decompose(value.ToString("R", CultureInfo.InvariantCulture));
        if (digits.Length == 1)
        {
            var two = value.ToString("E1", CultureInfo.InvariantCulture);
            if (double.Parse(two, CultureInfo.InvariantCulture) == value)
            {
                (digits, exponent) = Decompose(two);
            }
        }
        if (value >= 1e-3 && value < 1e7)
        {
            var point = exponent + 1;
            string intPart, fracPart;
            if (point <= 0)
            {
                (intPart, fracPart) = ("0", new string('0', -point) + digits);
            }
            else if (point >= digits.Length)
            {
                (intPart, fracPart) = (digits + new string('0', point - digits.Length), "0");
            }
            else
            {
                (intPart, fracPart) = (digits[..point], digits[point..]);
            }
            return sign + intPart + "." + fracPart;
        }
        var frac = digits.Length > 1 ? digits[1..] : "0";
        return sign + digits[..1] + "." + frac + "E" + exponent.ToString(CultureInfo.InvariantCulture);
    }

    /// <summary>
    /// 把正数的十进制文本（<c>123.45</c>、<c>1.5E-05</c>、<c>1E+23</c>）拆成去掉首尾 0 的有效数字与科学计数的指数（value = d.ddd × 10^exponent）。
    /// </summary>
    private static (string Digits, int Exponent) Decompose(string text)
    {
        var e = 0;
        var at = text.IndexOfAny(['E', 'e']);
        if (at >= 0)
        {
            e = int.Parse(text[(at + 1)..], NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
            text = text[..at];
        }
        var dot = text.IndexOf('.', StringComparison.Ordinal);
        var intLength = dot < 0 ? text.Length : dot;
        var all = dot < 0 ? text : text.Remove(dot, 1);
        var leading = 0;
        while (leading < all.Length - 1 && all[leading] == '0')
        {
            leading++;
        }
        var digits = all[leading..].TrimEnd('0');
        if (digits.Length == 0)
        {
            digits = "0";
        }
        return (digits, intLength - 1 + e - leading);
    }
}
