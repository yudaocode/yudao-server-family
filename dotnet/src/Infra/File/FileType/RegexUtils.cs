using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 把 tika-mimetypes.xml 里出现的 Java 正则翻译成 .NET 正则。.NET 支持反向引用、环视，这里只抹平两边的语法差异：
/// <list type="bullet">
/// <item><c>\s \d \w</c>：Java 默认只认 ASCII（<c>\s</c> 是 <c>[ \t\n\x0B\f\r]</c>），.NET 认 Unicode，所以展开成显式字符集。</item>
/// <item><c>.</c>：Java 非 DOTALL 时排除 \n、\r、U+0085、U+2028、U+2029 五种行终止符，.NET 只排除 \n。</item>
/// <item><c>(?s)</c>、<c>(?i)</c>：只出现在整条正则开头，<c>(?s)</c> 改成翻译 <c>.</c> 的方式，<c>(?i)</c> 原样保留。</item>
/// <item>占有量词、字符类里的嵌套 <c>[</c> 与 <c>&amp;&amp;</c>、<c>\p{..}</c>、<c>\Q..\E</c> 等 .NET 没有对应物的写法直接拒绝，
/// 以免悄悄改变语义；换新的 tika-mimetypes.xml 时由模型转储测试报警。</item>
/// </list>
/// 字符串匹配的锚定语义：<see cref="CompileLookingAt"/> 对应 <c>Matcher.lookingAt()</c>（从起点匹配，不要求到末尾），
/// <see cref="CompileMatches"/> 对应 <c>String.matches()</c>（整串匹配）。
/// </summary>
internal static class RegexUtils
{
    private const string JavaWhitespaceChars = @" \t\n\x0B\f\r";

    /// <summary>Java 非 DOTALL 时 <c>.</c> 的含义，仅限 BMP 码元（magic 的输入是 Latin-1 字符）。</summary>
    private const string DotClass = @"[^\n\r\u0085\u2028\u2029]";

    /// <summary>
    /// 文件名 glob 的 <c>.</c>：Java 按码点匹配，一个代理对只算一个字符；这里让代理对整体匹配，孤立的代理项各算一个。
    /// </summary>
    private const string DotClassCodePoint =
        @"(?:[\uD800-\uDBFF][\uDC00-\uDFFF]|[^\n\r\u0085\u2028\u2029\uD800-\uDBFF]|[\uD800-\uDBFF](?![\uDC00-\uDFFF]))";

    private const string DotAllCodePoint = @"(?:[\uD800-\uDBFF][\uDC00-\uDFFF]|[\s\S])";

    private const string DotAll = @"[\s\S]";

    /// <summary>对应 <c>Matcher.lookingAt</c>：从输入起点开始匹配。</summary>
    public static Regex CompileLookingAt(string javaPattern)
    {
        return new Regex(@"\A(?:" + Translate(javaPattern, codePointDot: false) + ")", RegexOptions.CultureInvariant);
    }

    /// <summary>对应 <c>String.matches</c>：整串匹配。</summary>
    public static Regex CompileMatches(string javaPattern)
    {
        return new Regex(@"\A(?:" + Translate(javaPattern, codePointDot: true) + @")\z", RegexOptions.CultureInvariant);
    }

    /// <summary>翻译失败（遇到不支持的构造）时抛出 <see cref="NotSupportedException"/>。</summary>
    internal static string Translate(string pattern, bool codePointDot)
    {
        var sb = new StringBuilder(pattern.Length + 16);
        var dotAll = false;
        var inClass = false;
        var i = 0;
        while (i < pattern.Length)
        {
            var c = pattern[i];
            if (inClass)
            {
                i = TranslateInClass(pattern, i, sb, ref inClass);
                continue;
            }
            switch (c)
            {
                case '\\':
                    i = TranslateEscape(pattern, i, sb);
                    break;
                case '(':
                    i = TranslateGroupStart(pattern, i, sb, ref dotAll);
                    break;
                case '[':
                    inClass = true;
                    sb.Append('[');
                    i++;
                    if (i < pattern.Length && pattern[i] == '^')
                    {
                        sb.Append('^');
                        i++;
                    }
                    // Java 与 .NET 都把紧跟在 [ 或 [^ 之后的 ] 当字面量处理的差异不在这份 XML 里出现，遇到就拒绝
                    if (i < pattern.Length && pattern[i] == ']')
                    {
                        throw new NotSupportedException("字符类以 ] 开头: " + pattern);
                    }
                    break;
                case '.':
                    sb.Append(dotAll
                        ? (codePointDot ? DotAllCodePoint : DotAll)
                        : (codePointDot ? DotClassCodePoint : DotClass));
                    i++;
                    break;
                case '*':
                case '+':
                case '?':
                    sb.Append(c);
                    i++;
                    if (i < pattern.Length && pattern[i] == '+')
                    {
                        throw new NotSupportedException("占有量词: " + pattern);
                    }
                    break;
                case '{':
                    i = TranslateBrace(pattern, i, sb);
                    break;
                default:
                    sb.Append(c);
                    i++;
                    break;
            }
        }
        if (inClass)
        {
            throw new NotSupportedException("字符类没有闭合: " + pattern);
        }
        return sb.ToString();
    }

    private static int TranslateGroupStart(string pattern, int i, StringBuilder sb, ref bool dotAll)
    {
        // 内联标志 (?s) (?i) (?is)：只支持出现在整条正则开头
        if (i + 1 < pattern.Length && pattern[i + 1] == '?')
        {
            var close = pattern.IndexOf(')', i + 2);
            if (close > i + 2 && IsFlagText(pattern.AsSpan(i + 2, close - i - 2)))
            {
                if (i != 0)
                {
                    throw new NotSupportedException("内联标志不在开头: " + pattern);
                }
                var flags = pattern.Substring(i + 2, close - i - 2);
                if (flags.Contains('s', StringComparison.Ordinal))
                {
                    dotAll = true;
                }
                if (flags.Contains('i', StringComparison.Ordinal))
                {
                    sb.Append("(?i)");
                }
                return close + 1;
            }
        }
        sb.Append('(');
        return i + 1;
    }

    private static bool IsFlagText(ReadOnlySpan<char> s)
    {
        foreach (var ch in s)
        {
            if (ch is not ('s' or 'i'))
            {
                return false;
            }
        }
        return true;
    }

    private static int TranslateBrace(string pattern, int i, StringBuilder sb)
    {
        // 量词 {n} {n,} {n,m}：原样复制，之后不能跟占有量词的 +
        var close = pattern.IndexOf('}', i);
        if (close > i + 1 && IsQuantifierBody(pattern.AsSpan(i + 1, close - i - 1)))
        {
            sb.Append(pattern, i, close - i + 1);
            if (close + 1 < pattern.Length && pattern[close + 1] == '+')
            {
                throw new NotSupportedException("占有量词: " + pattern);
            }
            return close + 1;
        }
        sb.Append('{');
        return i + 1;
    }

    private static bool IsQuantifierBody(ReadOnlySpan<char> s)
    {
        var comma = false;
        var digits = 0;
        foreach (var ch in s)
        {
            if (ch is >= '0' and <= '9')
            {
                digits++;
            }
            else if (ch == ',' && !comma && digits > 0)
            {
                comma = true;
            }
            else
            {
                return false;
            }
        }
        return digits > 0;
    }

    private static int TranslateEscape(string pattern, int i, StringBuilder sb)
    {
        if (i + 1 >= pattern.Length)
        {
            throw new NotSupportedException("正则以反斜杠结尾: " + pattern);
        }
        var n = pattern[i + 1];
        switch (n)
        {
            case 's':
                sb.Append('[').Append(JavaWhitespaceChars).Append(']');
                return i + 2;
            case 'S':
                sb.Append("[^").Append(JavaWhitespaceChars).Append(']');
                return i + 2;
            case 'd':
                sb.Append("[0-9]");
                return i + 2;
            case 'D':
                sb.Append("[^0-9]");
                return i + 2;
            case 'w':
                sb.Append("[a-zA-Z_0-9]");
                return i + 2;
            case 'W':
                sb.Append("[^a-zA-Z_0-9]");
                return i + 2;
            case 'x':
                return CopyHexEscape(pattern, i, 2, sb);
            case 'u':
                return CopyHexEscape(pattern, i, 4, sb);
            case 'b':
            case 'A':
            case 'z':
            case 't':
            case 'n':
            case 'r':
            case 'f':
                sb.Append('\\').Append(n);
                return i + 2;
            case >= '1' and <= '9':
                // 反向引用；.NET 与 Java 对 \1 的含义一致
                sb.Append('\\').Append(n);
                return i + 2;
            default:
                if (n < 0x80 && !char.IsAsciiLetterOrDigit(n))
                {
                    sb.Append('\\').Append(n);
                    return i + 2;
                }
                throw new NotSupportedException("不支持的转义 \\" + n + ": " + pattern);
        }
    }

    private static int CopyHexEscape(string pattern, int i, int digits, StringBuilder sb)
    {
        if (i + 2 + digits > pattern.Length)
        {
            throw new NotSupportedException("十六进制转义不完整: " + pattern);
        }
        for (var k = 0; k < digits; k++)
        {
            if (!char.IsAsciiHexDigit(pattern[i + 2 + k]))
            {
                throw new NotSupportedException("十六进制转义非法: " + pattern);
            }
        }
        sb.Append(pattern, i, 2 + digits);
        return i + 2 + digits;
    }

    private static int TranslateInClass(string pattern, int i, StringBuilder sb, ref bool inClass)
    {
        var c = pattern[i];
        switch (c)
        {
            case '\\':
                if (i + 1 >= pattern.Length)
                {
                    throw new NotSupportedException("正则以反斜杠结尾: " + pattern);
                }
                var n = pattern[i + 1];
                switch (n)
                {
                    case 's':
                        sb.Append(JavaWhitespaceChars);
                        return i + 2;
                    case 'd':
                        sb.Append("0-9");
                        return i + 2;
                    case 'w':
                        sb.Append("a-zA-Z_0-9");
                        return i + 2;
                    case 'x':
                        return CopyHexEscape(pattern, i, 2, sb);
                    case 'u':
                        return CopyHexEscape(pattern, i, 4, sb);
                    case 'n':
                    case 'r':
                    case 't':
                    case 'f':
                        sb.Append('\\').Append(n);
                        return i + 2;
                    default:
                        if (n < 0x80 && !char.IsAsciiLetterOrDigit(n))
                        {
                            sb.Append('\\').Append(n);
                            return i + 2;
                        }
                        throw new NotSupportedException("字符类里不支持的转义 \\" + n + ": " + pattern);
                }
            case ']':
                inClass = false;
                sb.Append(']');
                return i + 1;
            case '[':
                throw new NotSupportedException("字符类嵌套: " + pattern);
            case '&' when i + 1 < pattern.Length && pattern[i + 1] == '&':
                throw new NotSupportedException("字符类交集: " + pattern);
            default:
                sb.Append(c);
                return i + 1;
        }
    }
}
