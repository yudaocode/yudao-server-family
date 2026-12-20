using System.Globalization;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 与 Java 字符串语义对齐的小工具：大小写转换、trim、空白判定、比较与整数解析。
/// .NET 的 string 与 Java 一样是 UTF-16 码元序列，所以下标、长度、字典序都直接按码元处理。
/// </summary>
internal static class JavaStrings
{
    /// <summary>
    /// 近似 <c>String.toLowerCase(Locale.ENGLISH)</c>：Java 把 U+0130 展开成 i 加组合点 U+0307，.NET 的逐字符小写不展开。
    /// 词尾的希腊 sigma 在 Java 里变成 \u03C2，这里仍是 \u03C3，不会出现在任何已知扩展名里。
    /// </summary>
    public static string ToLowerEnglish(string s)
    {
        return s.Replace("\u0130", "i\u0307", StringComparison.Ordinal).ToLowerInvariant();
    }

    /// <summary>对应 <c>String.trim()</c>：去掉两端所有码元不大于空格（U+0020）的字符。</summary>
    public static string Trim(string s)
    {
        var start = 0;
        var end = s.Length;
        while (start < end && s[start] <= ' ')
        {
            start++;
        }
        while (end > start && s[end - 1] <= ' ')
        {
            end--;
        }
        return start == 0 && end == s.Length ? s : s[start..end];
    }

    /// <summary>对应 <c>String.compareTo</c>：按 UTF-16 码元字典序比较，只有符号有意义。</summary>
    public static int Compare(string a, string b)
    {
        return string.CompareOrdinal(a, b);
    }

    /// <summary>
    /// 对应 hutool <c>StrUtil.isBlank</c>（5.8.x）：null、空串或全部是空白字符。空白字符按 hutool <c>CharUtil.isBlankChar</c>：
    /// Character.isWhitespace、Character.isSpaceChar，以及 U+FEFF、U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
    /// </summary>
    public static bool IsBlank(string? s)
    {
        if (s is null)
        {
            return true;
        }
        foreach (var c in s)
        {
            if (!IsBlankChar(c))
            {
                return false;
            }
        }
        return true;
    }

    private static bool IsBlankChar(char c)
    {
        return IsJavaWhitespace(c) || IsSpaceChar(c) ||
            c is '\uFEFF' or '\u202A' or '\u0000' or '\u3164' or '\u2800' or '\u200C' or '\u180E';
    }

    /// <summary>对应 <c>Character.isSpaceChar</c>：Unicode 类别 Zs、Zl、Zp。</summary>
    public static bool IsSpaceChar(char c)
    {
        return CharUnicodeInfo.GetUnicodeCategory(c) is UnicodeCategory.SpaceSeparator
            or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator;
    }

    /// <summary>
    /// 对应 <c>Character.isWhitespace</c>：空格分隔符（不含不间断空格 U+00A0、U+2007、U+202F）、
    /// 行与段分隔符，以及 \t \n U+000B \f \r 和 U+001C 至 U+001F。
    /// </summary>
    public static bool IsJavaWhitespace(char c)
    {
        switch (c)
        {
            case '\t':
            case '\n':
            case '\u000B':
            case '\f':
            case '\r':
            case '\u001C':
            case '\u001D':
            case '\u001E':
            case '\u001F':
                return true;
            case '\u00A0':
            case '\u2007':
            case '\u202F':
                return false;
            default:
                return IsSpaceChar(c);
        }
    }

    /// <summary>对应 <c>Character.isISOControl</c>。</summary>
    public static bool IsIsoControl(char c)
    {
        return c <= '\u001F' || (c >= '\u007F' && c <= '\u009F');
    }

    /// <summary>
    /// 对应 <c>Integer.parseInt(s, radix)</c> 与 <c>Long.parseLong</c>：可带正负号，至少一位数字，超出范围抛出 <see cref="FormatException"/>。
    /// </summary>
    public static long ParseInteger(string s, int radix, long min, long max)
    {
        if (s.Length == 0)
        {
            throw new FormatException("空串不是整数");
        }
        var i = 0;
        var negative = false;
        if (s[0] is '-' or '+')
        {
            negative = s[0] == '-';
            i = 1;
        }
        if (i >= s.Length)
        {
            throw new FormatException("缺少数字: " + s);
        }
        decimal value = 0;
        for (; i < s.Length; i++)
        {
            var digit = DigitValue(s[i], radix);
            if (digit < 0)
            {
                throw new FormatException("非法数字: " + s);
            }
            value = (value * radix) + digit;
            if (value > 0x7FFFFFFFFFFFFFFFL + 1m)
            {
                throw new FormatException("数字过大: " + s);
            }
        }
        if (negative)
        {
            value = -value;
        }
        if (value < min || value > max)
        {
            throw new FormatException("数字超出范围: " + s);
        }
        return (long)value;
    }

    private static int DigitValue(char c, int radix)
    {
        int d;
        if (c is >= '0' and <= '9')
        {
            d = c - '0';
        }
        else if (c is >= 'a' and <= 'z')
        {
            d = c - 'a' + 10;
        }
        else if (c is >= 'A' and <= 'Z')
        {
            d = c - 'A' + 10;
        }
        else
        {
            return -1;
        }
        return d < radix ? d : -1;
    }

    /// <summary>对应 <c>Character.isDigit</c>：Unicode 类别 Nd。</summary>
    public static bool IsDigit(char c)
    {
        return CharUnicodeInfo.GetUnicodeCategory(c) == UnicodeCategory.DecimalDigitNumber;
    }
}
