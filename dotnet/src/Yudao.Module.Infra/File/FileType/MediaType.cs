using System.Buffers;
using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>org.apache.tika.mime.MediaType</c>：小写的 type/subtype 加按键排序的参数，相等与排序都按规范化后的字符串。
/// </summary>
internal sealed class MediaType
{
    // Java 正则 \s 的字符集合（比 .NET 的 \s 窄，且包含 \x0B）
    private const string Ws = @" \t\n\x0B\f\r";

    // 对应 MediaType.VALID_CHARS。Java 源码里的 \c\( 是控制字符转义（0x1C），其余字符与 RFC 2045 的 token 排除集一致
    private const string ValidChars = @"([^\x1c()<>@,;:\\""/\[\]?=" + Ws + @"]+)";

    private static readonly Regex TypePattern = new(
        @"\A[" + Ws + "]*" + ValidChars + "[" + Ws + "]*/[" + Ws + "]*" + ValidChars + "[" + Ws + @"]*(\z|;[\s\S]*)\z",
        RegexOptions.CultureInvariant);

    // 对应 CHARSET_FIRST_PATTERN（TIKA-350：charset 参数写在最前）。Java 源码里的 [^\c;\s] 中 \c; 是控制字符 {，
    // 并不排除分号，这里按实际语义还原。(?i) 在 Java 里只对 ASCII 生效，所以逐字母写成字符类，避免 .NET 的 Unicode 折叠。
    private static readonly Regex CharsetFirstPattern = new(
        @"\A[" + Ws + "]*([cC][hH][aA][rR][sS][eE][tT][" + Ws + "]*=[" + Ws + "]*[^{" + Ws + "]+)[" + Ws + "]*;[" + Ws + "]*" +
        ValidChars + "[" + Ws + "]*/[" + Ws + "]*" + ValidChars + "[" + Ws + @"]*\z",
        RegexOptions.CultureInvariant);

    private static readonly SearchValues<char> NeedQuote = SearchValues.Create("()<>@,;:\\\"/[]?= \t\n\u000B\f\r");

    private static readonly SearchValues<char> ParamSpecial = SearchValues.Create("()<>@,;:\\\"/[]?=");

    public static readonly MediaType OctetStream = MustParse("application/octet-stream");

    public static readonly MediaType Empty = MustParse("application/x-empty");

    public static readonly MediaType TextPlain = MustParse("text/plain");

    public static readonly MediaType TextHtml = MustParse("text/html");

    public static readonly MediaType ApplicationXml = MustParse("application/xml");

    public static readonly MediaType ApplicationZip = MustParse("application/zip");

    private readonly string _str;
    private readonly int _slash;
    private readonly int _semicolon;

    private MediaType(string str, int slash, int semicolon, SortedDictionary<string, string>? parameters)
    {
        _str = str;
        _slash = slash;
        _semicolon = semicolon;
        Parameters = parameters;
    }

    /// <summary>参数，按键的 UTF-16 码元序排序；没有参数时为 null。</summary>
    public SortedDictionary<string, string>? Parameters { get; }

    public bool HasParameters => Parameters is { Count: > 0 };

    public string TypeName => _str[.._slash];

    public string Subtype => _str[(_slash + 1).._semicolon];

    private static MediaType MustParse(string s)
    {
        return Parse(s) ?? throw new InvalidOperationException("filetype: invalid media type " + s);
    }

    /// <summary>对应 <c>MediaType(String, String, Map)</c>：类型名、子类型名去空白并转小写，参数名同样处理，按键排序。</summary>
    private static MediaType Create(string type, string subtype, Dictionary<string, string>? parameters)
    {
        type = JavaStrings.ToLowerEnglish(JavaStrings.Trim(type));
        subtype = JavaStrings.ToLowerEnglish(JavaStrings.Trim(subtype));
        var slash = type.Length;
        var semicolon = slash + 1 + subtype.Length;
        if (parameters is null || parameters.Count == 0)
        {
            return new MediaType(type + "/" + subtype, slash, semicolon, null);
        }

        var sorted = new SortedDictionary<string, string>(StringComparer.Ordinal);
        foreach (var (k, v) in parameters)
        {
            sorted[JavaStrings.ToLowerEnglish(JavaStrings.Trim(k))] = v;
        }
        var sb = new StringBuilder();
        sb.Append(type).Append('/').Append(subtype);
        foreach (var (k, v) in sorted)
        {
            sb.Append("; ").Append(k).Append('=');
            if (v.AsSpan().ContainsAny(NeedQuote))
            {
                sb.Append('"');
                foreach (var ch in v)
                {
                    if (ParamSpecial.Contains(ch))
                    {
                        sb.Append('\\');
                    }
                    sb.Append(ch);
                }
                sb.Append('"');
            }
            else
            {
                sb.Append(v);
            }
        }
        return new MediaType(sb.ToString(), slash, semicolon, sorted);
    }

    /// <summary>对应 <c>MediaType(MediaType, Map)</c>：在已有类型上并入参数，同名参数以新值为准。</summary>
    public static MediaType WithParameters(MediaType type, SortedDictionary<string, string> parameters)
    {
        var union = new Dictionary<string, string>(StringComparer.Ordinal);
        if (type.Parameters is not null)
        {
            foreach (var (k, v) in type.Parameters)
            {
                union[k] = v;
            }
        }
        foreach (var (k, v) in parameters)
        {
            union[k] = v;
        }
        return Create(type.TypeName, type.Subtype, union);
    }

    private static bool IsSimpleName(string name)
    {
        if (name.Length == 0)
        {
            return false;
        }
        foreach (var c in name)
        {
            if (c is not ('-' or '+' or '.' or '_' or (>= '0' and <= '9') or (>= 'a' and <= 'z')))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>对应 <c>MediaType.parse</c>：无法解析时返回 null。</summary>
    public static MediaType? Parse(string? s)
    {
        if (s is null)
        {
            return null;
        }
        var slash = s.IndexOf('/', StringComparison.Ordinal);
        if (slash == -1)
        {
            return null;
        }
        if (IsSimpleName(s[..slash]) && IsSimpleName(s[(slash + 1)..]))
        {
            return new MediaType(s, slash, s.Length, null);
        }
        var m = TypePattern.Match(s);
        if (m.Success)
        {
            return Create(m.Groups[1].Value, m.Groups[2].Value, ParseParameters(m.Groups[3].Value));
        }
        m = CharsetFirstPattern.Match(s);
        if (m.Success)
        {
            return Create(m.Groups[2].Value, m.Groups[3].Value, ParseParameters(m.Groups[1].Value));
        }
        return null;
    }

    /// <summary>对应 <c>MediaType.parseParameters</c>：把 <c>; k1=v1; k2=v2</c> 拆成键值对，与 Java 一样不完整处理带引号的分号和等号。</summary>
    private static Dictionary<string, string>? ParseParameters(string s)
    {
        if (s.Length == 0)
        {
            return null;
        }
        var parameters = new Dictionary<string, string>(StringComparer.Ordinal);
        while (s.Length > 0)
        {
            var key = s;
            var value = string.Empty;
            var semi = s.IndexOf(';', StringComparison.Ordinal);
            if (semi != -1)
            {
                key = s[..semi];
                s = s[(semi + 1)..];
            }
            else
            {
                s = string.Empty;
            }
            var eq = key.IndexOf('=', StringComparison.Ordinal);
            if (eq != -1)
            {
                value = key[(eq + 1)..];
                key = key[..eq];
            }
            key = JavaStrings.Trim(key);
            if (key.Length > 0)
            {
                parameters[key] = Unquote(JavaStrings.Trim(value));
            }
        }
        return parameters;
    }

    private static string Unquote(string s)
    {
        var start = 0;
        var end = s.Length;
        while (start < end && s[start] is '"' or '\'')
        {
            start++;
        }
        while (end > start && s[end - 1] is '"' or '\'')
        {
            end--;
        }
        return s[start..end];
    }

    /// <summary>对应 getBaseType：去掉参数。</summary>
    public MediaType BaseType => HasParameters ? Parse(_str[.._semicolon])! : this;

    public bool EqualsType(MediaType? other)
    {
        return other is not null && string.Equals(_str, other._str, StringComparison.Ordinal);
    }

    public override string ToString()
    {
        return _str;
    }
}
