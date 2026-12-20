using System.Globalization;

namespace Yudao.Framework.Common.Util;

/// <summary>
/// Java / Hutool 字符串语义的移植，按 UTF-16 码元处理（与 Java char 一致）。
/// </summary>
public static class StringUtils
{
    /// <summary>
    /// Java String#trim：只去掉首尾 &lt;= U+0020 的字符（不去 U+00A0 等 Unicode 空白）。
    /// </summary>
    public static string Trim(string text)
    {
        var start = 0;
        var end = text.Length;
        while (start < end && text[start] <= ' ')
        {
            start++;
        }
        while (end > start && text[end - 1] <= ' ')
        {
            end--;
        }
        return start == 0 && end == text.Length ? text : text[start..end];
    }

    /// <summary>
    /// Hutool StrUtil.isBlank：null、空串或全部是空白（Character.isWhitespace 及 BOM、零宽等 Hutool 认定的空白）。
    /// </summary>
    public static bool IsBlank(string? text)
    {
        if (string.IsNullOrEmpty(text))
        {
            return true;
        }
        foreach (var c in text)
        {
            if (!IsBlankChar(c))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>
    /// Hutool 5.8.48 CharUtil.isBlankChar：Character.isWhitespace、Character.isSpaceChar，以及 U+FEFF、U+202A、U+0000、
    /// U+3164（韩文填充）、U+2800（盲文空白）、U+200C（零宽非连接符）、U+180E（蒙古文元音分隔符）。U+200B、U+0085 不算（核对 jar 字节码，
    /// 同 Go hutool.IsBlankChar 的实跑）。
    /// </summary>
    public static bool IsBlankChar(char c) =>
        IsJavaWhitespace(c) || IsJavaSpaceChar(c)
        || c is '\uFEFF' or '\u202A' or '\u0000' or '\u3164' or '\u2800' or '\u200C' or '\u180E';

    /// <summary>
    /// Java Character.isWhitespace：Unicode 空白分隔符（不含不换行空格 U+00A0、U+2007、U+202F）与 U+0009–U+000D、U+001C–U+001F。
    /// </summary>
    public static bool IsJavaWhitespace(char c)
    {
        if (c is >= '\u0009' and <= '\u000D' or >= '\u001C' and <= '\u001F')
        {
            return true;
        }
        if (c is '\u00A0' or '\u2007' or '\u202F')
        {
            return false;
        }
        var category = CharUnicodeInfo.GetUnicodeCategory(c);
        return category is UnicodeCategory.SpaceSeparator or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator;
    }

    /// <summary>
    /// Java Character.isSpaceChar：Unicode 空白分隔符（含不换行空格）。
    /// </summary>
    public static bool IsJavaSpaceChar(char c)
    {
        var category = CharUnicodeInfo.GetUnicodeCategory(c);
        return category is UnicodeCategory.SpaceSeparator or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator;
    }

    /// <summary>
    /// Spring StringUtils.hasText：有一个字符不是 Character.isWhitespace 即为 true。
    /// </summary>
    public static bool HasText([System.Diagnostics.CodeAnalysis.NotNullWhen(true)] string? text)
    {
        if (string.IsNullOrEmpty(text))
        {
            return false;
        }
        foreach (var c in text)
        {
            if (!IsJavaWhitespace(c))
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>
    /// Java Integer.parseInt（bits=32）/ Long.parseLong（bits=64）：可带一个正负号，数字可以是 BMP 内任意 Unicode
    /// 十进制数字（Character.digit 按 char 判断），超出范围或有其它字符返回 null。
    /// </summary>
    public static long? ParseInt(string text, int bits)
    {
        var index = 0;
        var negative = false;
        if (text.Length > 0 && (text[0] == '+' || text[0] == '-'))
        {
            negative = text[0] == '-';
            index = 1;
        }
        if (index >= text.Length)
        {
            return null;
        }
        var limit = 1UL << (bits - 1); // 负数可到 limit，正数到 limit-1
        ulong value = 0;
        for (; index < text.Length; index++)
        {
            var digit = Digit(text[index]);
            if (digit < 0 || value > (limit - (ulong)digit) / 10)
            {
                return null;
            }
            value = value * 10 + (ulong)digit;
        }
        if (negative)
        {
            return -(long)(value - 1) - 1;
        }
        return value > limit - 1 ? null : (long)value;
    }

    /// <summary>
    /// Character.digit(char, 10)：Unicode 十进制数字（Nd）的值，不是数字时返回 -1。
    /// </summary>
    public static int Digit(char c)
    {
        if (c is >= '0' and <= '9')
        {
            return c - '0';
        }
        return CharUnicodeInfo.GetUnicodeCategory(c) == UnicodeCategory.DecimalDigitNumber
            ? CharUnicodeInfo.GetDecimalDigitValue(c)
            : -1;
    }

    /// <summary>
    /// java.net.URLEncoder#encode(text, UTF_8)：字母、数字与 <c>.-*_</c> 不变，空格为 <c>+</c>，其余按 UTF-8 字节写成大写的 %XX。
    /// </summary>
    public static string UrlEncode(string text)
    {
        const string Hex = "0123456789ABCDEF";
        var builder = new System.Text.StringBuilder(text.Length);
        foreach (var b in System.Text.Encoding.UTF8.GetBytes(text))
        {
            var ch = (char)b;
            if (ch is >= 'a' and <= 'z' or >= 'A' and <= 'Z' or >= '0' and <= '9' or '.' or '-' or '*' or '_')
            {
                builder.Append(ch);
            }
            else if (ch == ' ')
            {
                builder.Append('+');
            }
            else
            {
                builder.Append('%').Append(Hex[b >> 4]).Append(Hex[b & 15]);
            }
        }
        return builder.ToString();
    }

    /// <summary>
    /// 按 Unicode 码位截断到最多 limit 个字符（MySQL varchar 列宽按字符计），不拆开代理对。
    /// </summary>
    public static string Truncate(string? text, int limit)
    {
        if (text is null)
        {
            return "";
        }
        if (text.Length <= limit)
        {
            return text;
        }
        var count = 0;
        var index = 0;
        while (index < text.Length && count < limit)
        {
            index += char.IsSurrogatePair(text, index) ? 2 : 1;
            count++;
        }
        return text[..index];
    }
}
