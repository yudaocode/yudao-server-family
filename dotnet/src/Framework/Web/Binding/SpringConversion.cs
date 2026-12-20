using System.Globalization;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Web.Binding;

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
            if (!StringUtils.IsJavaWhitespace(c))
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
        return StringUtils.ParseInt(text, bits);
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
        var decimalDigit = StringUtils.Digit(c);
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
        switch (StringUtils.Trim(raw).ToLowerInvariant())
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

    /// <summary>
    /// NumberUtils.parseNumber 的 BigDecimal（JDK 17 <c>new BigDecimal(String)</c>）：可带一个正负号，数字为 Character.isDigit（全角、阿拉伯-印度数字也算），
    /// 至多一个小数点，<c>e</c>/<c>E</c> 后为指数（可带正负号，最多 10 位非零数字）。失败时 <paramref name="error"/> 为 JDK 的 NumberFormatException 消息
    /// （读越界时 JDK 抛不带消息的异常，Spring 拼出 <c>null</c>）。成功时无标度整数与标度同 Java（<c>12.50</c> 为 1250、标度 2，
    /// <c>1e2</c> 为 1、标度 -2），不受 .NET decimal 的范围限制。输入应已去掉全部空白且不为空。
    /// </summary>
    public static bool TryParseBigDecimal(string text, out BigDecimal value, out string error)
    {
        value = default;
        error = "";
        var index = 0;
        var negative = false;
        if (text[0] == '-')
        {
            negative = true;
            index = 1;
        }
        else if (text[0] == '+')
        {
            index = 1;
        }
        var digits = new System.Text.StringBuilder(text.Length);
        var dot = false;
        long scale = 0;
        long exponent = 0;
        for (; index < text.Length; index++)
        {
            var c = text[index];
            var digit = StringUtils.Digit(c);
            if (digit >= 0)
            {
                digits.Append((char)('0' + digit));
                if (dot)
                {
                    scale++;
                }
            }
            else if (c == '.')
            {
                if (dot)
                {
                    error = "Character array contains more than one decimal point.";
                    return false;
                }
                dot = true;
            }
            else if (c is 'e' or 'E')
            {
                if (!TryParseBigDecimalExponent(text, index, out exponent, out error))
                {
                    return false;
                }
                if ((int)exponent != exponent)
                {
                    error = "Exponent overflow.";
                    return false;
                }
                break;
            }
            else
            {
                error = $"Character {c} is neither a decimal digit number, decimal point, nor \"e\" notation exponential mark.";
                return false;
            }
        }
        if (digits.Length == 0)
        {
            error = "No digits found.";
            return false;
        }
        // BigDecimal#adjustScale：scale - exp 要落在 int 范围内
        var adjusted = scale - exponent;
        if (adjusted is > int.MaxValue or < int.MinValue)
        {
            error = "Scale out of range.";
            return false;
        }
        // 值 = 无标度整数 × 10^-adjusted，原样保留（0 也保留标度，同 Java 的 0.00、0E+3）
        var unscaled = System.Numerics.BigInteger.Parse(digits.ToString(), CultureInfo.InvariantCulture);
        value = new BigDecimal(negative ? -unscaled : unscaled, (int)adjusted);
        return true;
    }

    /// <summary>
    /// JDK 17 BigDecimal#parseExp：<paramref name="at"/> 指向 <c>e</c>。读越界（<c>1e</c>、<c>1e+</c>）为不带消息的异常（<c>null</c>）。
    /// </summary>
    private static bool TryParseBigDecimalExponent(string text, int at, out long exponent, out string error)
    {
        exponent = 0;
        error = "null";
        var offset = at + 1;
        var length = text.Length - at - 1;
        if (offset >= text.Length)
        {
            return false;
        }
        var c = text[offset];
        var negative = c == '-';
        if (negative || c == '+')
        {
            offset++;
            length--;
            if (offset >= text.Length)
            {
                return false;
            }
            c = text[offset];
        }
        while (length > 10 && (c == '0' || StringUtils.Digit(c) == 0))
        {
            offset++;
            length--;
            c = text[offset];
        }
        if (length > 10)
        {
            error = "Too many nonzero exponent digits.";
            return false;
        }
        for (; ; length--)
        {
            var digit = StringUtils.Digit(c);
            if (digit < 0)
            {
                error = "Not a digit.";
                return false;
            }
            exponent = exponent * 10 + digit;
            if (length == 1)
            {
                break;
            }
            offset++;
            c = text[offset];
        }
        if (negative)
        {
            exponent = -exponent;
        }
        return true;
    }

    /// <summary>
    /// NumberUtils.parseNumber 的 Double、Float（<c>Double.valueOf</c>、<c>Float.valueOf</c>，JDK 17 FloatingDecimal#readJavaFormatString）：
    /// 先 String#trim；可带一个正负号；<c>NaN</c>、<c>Infinity</c>（区分大小写）；十进制只认 ASCII 数字，至多一个小数点（第二个小数点为
    /// 「multiple points」），可带指数，末尾可带一个 <c>f</c>/<c>F</c>/<c>d</c>/<c>D</c>；其它为 <c>For input string: "原文"</c>。
    /// 符号后的 <c>0x</c>/<c>0X</c> 为十六进制浮点（<c>0x1.8p1</c>，见 <see cref="TryParseHexFloating"/>），格式不符同样是 For input string。
    /// 十进制数值由 .NET 按 IEEE 正确舍入解析（溢出为无穷，下溢为 0）。
    /// </summary>
    public static bool TryParseJavaFloating(string raw, bool toFloat, out double value, out string error)
    {
        value = 0;
        var text = StringUtils.Trim(raw);
        error = $"For input string: \"{text}\"";
        if (text.Length == 0)
        {
            error = "empty String";
            return false;
        }
        var index = 0;
        var negative = false;
        if (text[0] is '+' or '-')
        {
            negative = text[0] == '-';
            index = 1;
        }
        var rest = text[index..];
        if (rest == "NaN")
        {
            value = double.NaN;
            return true;
        }
        if (rest == "Infinity")
        {
            value = negative ? double.NegativeInfinity : double.PositiveInfinity;
            return true;
        }
        if (rest.StartsWith("0x", StringComparison.Ordinal) || rest.StartsWith("0X", StringComparison.Ordinal))
        {
            return TryParseHexFloating(text, index + 2, negative, toFloat, out value);
        }
        var dot = false;
        var digits = 0;
        for (; index < text.Length; index++)
        {
            var c = text[index];
            if (c is >= '0' and <= '9')
            {
                digits++;
            }
            else if (c == '.')
            {
                if (dot)
                {
                    error = "multiple points";
                    return false;
                }
                dot = true;
            }
            else
            {
                break;
            }
        }
        if (digits == 0)
        {
            return false;
        }
        var end = index;
        if (index < text.Length && text[index] is 'e' or 'E')
        {
            index++;
            if (index < text.Length && text[index] is '+' or '-')
            {
                index++;
            }
            var exponentStart = index;
            while (index < text.Length && text[index] is >= '0' and <= '9')
            {
                index++;
            }
            if (index == exponentStart)
            {
                return false;
            }
            end = index;
        }
        if (index < text.Length && !(index == text.Length - 1 && text[index] is 'f' or 'F' or 'd' or 'D'))
        {
            return false;
        }
        var number = text[..end];
        const NumberStyles styles = NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint | NumberStyles.AllowExponent;
        if (toFloat)
        {
            value = float.Parse(number, styles, CultureInfo.InvariantCulture);
            return true;
        }
        value = double.Parse(number, styles, CultureInfo.InvariantCulture);
        return true;
    }

    /// <summary>
    /// JDK 17 FloatingDecimal#parseHexString：<paramref name="text"/> 已 trim，<paramref name="at"/> 指向 <c>0x</c> 之后。格式同 JDK 的正则
    /// <c>[+-]?0[xX](十六进制数字+\.?|十六进制数字*\.十六进制数字+)[pP][+-]?ASCII数字+[fFdD]?</c>（十六进制数字只认 ASCII），不符时返回 false
    /// （调用方报 <c>For input string</c>）。数值按二进制精确值就近舍入到 double 或直接舍入到 float（平局取偶，含次正规数，溢出为无穷，
    /// 0 保留符号）；指数超出 long 时同 Java 为无穷或 0（尾数为 0 时仍为 0）。单测对照 JDK 17.0.17 实跑（<c>testdata/hex-float-java-probe.tsv</c>）。
    /// </summary>
    private static bool TryParseHexFloating(string text, int at, bool negative, bool toFloat, out double value)
    {
        value = 0;
        var index = at;
        var digits = new System.Text.StringBuilder("0", text.Length);
        var integerDigits = 0;
        while (index < text.Length && IsAsciiHexDigit(text[index]))
        {
            digits.Append(text[index++]);
            integerDigits++;
        }
        var fractionDigits = 0;
        if (index < text.Length && text[index] == '.')
        {
            index++;
            while (index < text.Length && IsAsciiHexDigit(text[index]))
            {
                digits.Append(text[index++]);
                fractionDigits++;
            }
        }
        if (integerDigits + fractionDigits == 0 || index >= text.Length || text[index] is not ('p' or 'P'))
        {
            return false;
        }
        index++;
        var exponentNegative = false;
        if (index < text.Length && text[index] is '+' or '-')
        {
            exponentNegative = text[index] == '-';
            index++;
        }
        var exponentStart = index;
        long exponent = 0;
        while (index < text.Length && text[index] is >= '0' and <= '9')
        {
            // 尾数最多几千位，指数超过 1000 万后结果只会是无穷或 0，不再累加
            if (exponent < 10_000_000)
            {
                exponent = exponent * 10 + (text[index] - '0');
            }
            index++;
        }
        if (index == exponentStart || (index < text.Length && !(index == text.Length - 1 && text[index] is 'f' or 'F' or 'd' or 'D')))
        {
            return false;
        }
        var mantissa = System.Numerics.BigInteger.Parse(digits.ToString(), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
        var magnitude = mantissa.IsZero ? 0d : RoundBinary(mantissa, (exponentNegative ? -exponent : exponent) - 4L * fractionDigits, toFloat);
        value = negative ? -magnitude : magnitude;
        return true;
    }

    private static bool IsAsciiHexDigit(char c) => c is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F';

    /// <summary>
    /// 正整数 <paramref name="mantissa"/> × 2^<paramref name="exponent"/> 就近舍入（平局取偶）到 double（53 位、最小指数 -1074）或 float
    /// （24 位、最小指数 -149），超出最大值为正无穷。
    /// </summary>
    private static double RoundBinary(System.Numerics.BigInteger mantissa, long exponent, bool toFloat)
    {
        var precision = toFloat ? 24 : 53;
        long minUlp = toFloat ? -149 : -1074;
        long maxTop = toFloat ? 127 : 1023;
        var bitLength = (long)mantissa.GetBitLength();
        var top = bitLength - 1 + exponent;
        if (top > maxTop)
        {
            return double.PositiveInfinity;
        }
        var ulp = Math.Max(top - (precision - 1), minUlp);
        var shift = ulp - exponent;
        System.Numerics.BigInteger rounded;
        if (shift <= 0)
        {
            rounded = mantissa << (int)-shift;
        }
        else if (shift > bitLength)
        {
            rounded = System.Numerics.BigInteger.Zero;
        }
        else
        {
            rounded = mantissa >> (int)shift;
            var remainder = mantissa - (rounded << (int)shift);
            var half = System.Numerics.BigInteger.One << (int)(shift - 1);
            if (remainder > half || (remainder == half && !rounded.IsEven))
            {
                rounded += 1;
            }
        }
        // rounded 不超过 2^precision，转换无误差；乘 2 的幂只在溢出时变成无穷
        return toFloat ? MathF.ScaleB((float)rounded, (int)ulp) : Math.ScaleB((double)rounded, (int)ulp);
    }
}
