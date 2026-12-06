using System.Globalization;
using Yudao.Framework.Common;

namespace Yudao.Framework.Web;

/// <summary>
/// Spring 6.2 把请求参数字符串转成目标类型的规则（StringToNumberConverterFactory + NumberUtils.parseNumber、
/// StringToBooleanConverter），以及转换失败时的文案（MethodArgumentTypeMismatchException、BindException）。
/// </summary>
public static class SpringConversion
{
    /// <summary>
    /// Spring StringUtils.trimAllWhitespace：去掉全部 Character.isWhitespace 的字符。
    /// </summary>
    public static string TrimAllWhitespace(string text)
    {
        var builder = new System.Text.StringBuilder(text.Length);
        foreach (var c in text)
        {
            if (!JavaText.IsJavaWhitespace(c))
            {
                builder.Append(c);
            }
        }
        return builder.Length == text.Length ? text : builder.ToString();
    }

    /// <summary>
    /// NumberUtils.parseNumber 的整数部分：<c>0x</c>/<c>0X</c>/<c>#</c> 前缀（可带 <c>-</c>）按十六进制（Long.decode），
    /// 其余按 Long.parseLong / Integer.parseInt（可带 <c>+</c>、<c>-</c>）。输入应已去掉全部空白。
    /// </summary>
    public static long? ParseInteger(string text, int bits)
    {
        var negative = text.StartsWith('-');
        var body = negative ? text[1..] : text;
        foreach (var prefix in HexPrefixes)
        {
            if (!body.StartsWith(prefix, StringComparison.Ordinal))
            {
                continue;
            }
            var digits = body[prefix.Length..];
            if (digits.Length == 0 || digits[0] is '+' or '-')
            {
                return null;
            }
            return ParseHex(negative ? "-" + digits : digits, bits);
        }
        return JavaText.ParseInt(text, bits);
    }

    private static readonly string[] HexPrefixes = ["0x", "0X", "#"];

    /// <summary>Long.parseLong(s, 16) / Integer.parseInt(s, 16)：可带一个正负号，Character.digit(c, 16)。</summary>
    private static long? ParseHex(string text, int bits)
    {
        var index = 0;
        var negative = false;
        if (text.Length > 0 && text[0] is '+' or '-')
        {
            negative = text[0] == '-';
            index = 1;
        }
        if (index >= text.Length)
        {
            return null;
        }
        var limit = 1UL << (bits - 1);
        ulong value = 0;
        for (; index < text.Length; index++)
        {
            var digit = HexDigit(text[index]);
            if (digit < 0 || value > (limit - (ulong)digit) / 16)
            {
                return null;
            }
            value = value * 16 + (ulong)digit;
        }
        if (negative)
        {
            return -(long)(value - 1) - 1;
        }
        return value > limit - 1 ? null : (long)value;
    }

    private static int HexDigit(char c)
    {
        var decimalDigit = JavaText.Digit(c);
        if (decimalDigit >= 0)
        {
            return decimalDigit;
        }
        return c switch
        {
            >= 'a' and <= 'f' => c - 'a' + 10,
            >= 'A' and <= 'F' => c - 'A' + 10,
            // Character.digit 也认全角拉丁字母
            >= 'Ａ' and <= 'Ｆ' => c - 'Ａ' + 10,
            >= 'ａ' and <= 'ｆ' => c - 'ａ' + 10,
            _ => -1,
        };
    }

    /// <summary>
    /// NumberUtils.parseNumber 失败时 NumberFormatException 的消息：十六进制前缀后以正负号开头为
    /// 「Sign character in wrong position」，其余十六进制为 <c>For input string: "去掉前缀的值" under radix 16</c>（负数带 <c>-</c>）；
    /// 十进制为 <c>For input string: "值"</c>。
    /// </summary>
    public static string NumberError(string text)
    {
        var negative = text.StartsWith('-');
        var body = negative ? text[1..] : text;
        foreach (var prefix in HexPrefixes)
        {
            if (!body.StartsWith(prefix, StringComparison.Ordinal))
            {
                continue;
            }
            var digits = body[prefix.Length..];
            if (digits.StartsWith('-') || digits.StartsWith('+'))
            {
                return "Sign character in wrong position";
            }
            return $"For input string: \"{(negative ? "-" + digits : digits)}\" under radix 16";
        }
        return $"For input string: \"{text}\"";
    }

    /// <summary>
    /// StringToBooleanConverter：去首尾空白（String#trim）后为空视为 null；true/on/yes/1 与 false/off/no/0（不区分大小写）；
    /// 其它值 ok 为 false。
    /// </summary>
    public static bool TryParseBoolean(string raw, out bool? value)
    {
        switch (JavaText.Trim(raw).ToLowerInvariant())
        {
            case "":
                value = null;
                return true;
            case "true" or "on" or "yes" or "1":
                value = true;
                return true;
            case "false" or "off" or "no" or "0":
                value = false;
                return true;
            default:
                value = null;
                return false;
        }
    }

    /// <summary>
    /// <c>@RequestParam</c> 转换失败（MethodArgumentTypeMismatchException）：
    /// 请求参数类型错误:Method parameter '名称': Failed to convert value of type '来源' to required type '目标'; 原因。
    /// </summary>
    public static ServiceException ParamMismatch(string name, string sourceType, string requiredType, string detail) =>
        ServiceException.TypeMismatch(
            $"Method parameter '{name}': Failed to convert value of type '{sourceType}' to required type '{requiredType}'; {detail}");

    /// <summary>
    /// 查询对象字段的数值类型不匹配（BindException → 请求参数不正确:默认文案）。
    /// </summary>
    public static ServiceException PropertyMismatch(string property, string javaType, string value) =>
        ServiceException.InvalidParam(
            $"Failed to convert property value of type 'java.lang.String' to required type '{javaType}' for property '{property}'; For input string: \"{value}\"");

    /// <summary>
    /// 去掉全部空白后为空得到 null；无法转换时返回 false。
    /// </summary>
    public static bool TryConvertInteger(string raw, int bits, out long? value, out string trimmed)
    {
        trimmed = TrimAllWhitespace(raw);
        if (trimmed.Length == 0)
        {
            value = null;
            return true;
        }
        value = ParseInteger(trimmed, bits);
        return value is not null;
    }

    internal static string Invariant(long value) => value.ToString(CultureInfo.InvariantCulture);
}
