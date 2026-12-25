using System.Globalization;
using System.Numerics;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Excel;

/// <summary>
/// 数值单元格的 <c>&lt;v&gt;</c> 原文按 Java <c>BigDecimal</c> 解析（<c>1.5601691300E10</c>、<c>1.9E1</c> 都要能读）：
/// 文法同 <c>new BigDecimal(String)</c>（可带符号、小数点与 <c>E</c> 指数）。读取时只扫描校验，取值时才物化，避免为每个单元格建大整数。
/// </summary>
internal static class ExcelNumber
{
    /// <summary>无标度整数的位数上限（Java 没有上限，这里防止构造超大数字拖慢转换）。</summary>
    private const int MaxDigits = 100_000;

    /// <summary>toPlainString 的长度上限。</summary>
    private const int MaxPlainLength = 1_000_000;

    private static readonly BigInteger Modulus = BigInteger.One << 64;

    /// <summary>原文是否是合法的 BigDecimal 文法。</summary>
    public static bool IsValid(string raw) => TryScan(raw, out _, out _, out _, out _);

    /// <summary>各种文字的十进制数字（如全角「１２」）换成 ASCII：<c>new BigDecimal(String)</c> 都接受，文本单元格转换前先换。</summary>
    public static string ToAsciiDigits(string text) => string.Create(text.Length, text, static (span, source) =>
    {
        for (var i = 0; i < span.Length; i++)
        {
            var digit = StringUtils.Digit(source[i]);
            span[i] = digit < 0 ? source[i] : (char)('0' + digit);
        }
    });

    /// <summary>
    /// <c>BigDecimal#toPlainString</c>（整数不带小数点，保留标度）。
    /// </summary>
    public static string ToPlainString(string raw) => Parse(raw).ToPlainString(MaxPlainLength);

    /// <summary>
    /// <c>BigDecimal#longValue</c>：取整数部分（向零截断），超出 long 范围时取低 64 位。
    /// </summary>
    public static long ToLongValue(string raw)
    {
        var value = Parse(raw);
        BigInteger integer;
        if (value.Scale > 0)
        {
            var digits = BigInteger.Abs(value.Unscaled).ToString(CultureInfo.InvariantCulture).Length;
            if (value.Scale >= digits)
            {
                return 0;
            }
            integer = BigInteger.Divide(value.Unscaled, BigInteger.Pow(10, value.Scale));
            return Low64(integer);
        }
        if (value.Scale == 0 || value.Unscaled.IsZero)
        {
            return Low64(value.Unscaled);
        }
        // 乘以 10^-标度，只要低 64 位：按 2^64 取模计算，指数再大也不会展开
        var power = BigInteger.ModPow(10, -(long)value.Scale, Modulus);
        return Low64(Mod(value.Unscaled) * power);
    }

    private static long Low64(BigInteger value) => unchecked((long)(ulong)Mod(value));

    private static BigInteger Mod(BigInteger value)
    {
        var remainder = value % Modulus;
        return remainder.Sign < 0 ? remainder + Modulus : remainder;
    }

    private static BigDecimal Parse(string raw)
    {
        if (!TryScan(raw, out var digitStart, out var digitEnd, out var scale, out var negative))
        {
            throw new ExcelException($"数值 {raw} 不合法");
        }
        // 小数点两侧的数字拼起来（去掉小数点）
        var digits = new System.Text.StringBuilder(digitEnd - digitStart);
        foreach (var c in raw.AsSpan(digitStart, digitEnd - digitStart))
        {
            if (c != '.')
            {
                digits.Append(c);
            }
        }
        if (digits.Length > MaxDigits)
        {
            throw new ExcelException($"数值的位数超过 {MaxDigits}");
        }
        var unscaled = BigInteger.Parse(digits.ToString(), NumberStyles.None, CultureInfo.InvariantCulture);
        return new BigDecimal(negative ? -unscaled : unscaled, scale);
    }

    /// <summary>
    /// 扫描 <c>[+-]digits[.digits][(e|E)[+-]digits]</c>（至少一位数字）；<paramref name="scale"/> 为小数位数减指数，必须在 int 范围内。
    /// </summary>
    private static bool TryScan(string raw, out int digitStart, out int digitEnd, out int scale, out bool negative)
    {
        digitStart = 0;
        digitEnd = 0;
        scale = 0;
        negative = false;
        var i = 0;
        if (i < raw.Length && raw[i] is '+' or '-')
        {
            negative = raw[i] == '-';
            i++;
        }
        digitStart = i;
        var digits = 0;
        var fraction = 0;
        var seenPoint = false;
        for (; i < raw.Length; i++)
        {
            var c = raw[i];
            if (c is >= '0' and <= '9')
            {
                digits++;
                if (seenPoint)
                {
                    fraction++;
                }
            }
            else if (c == '.' && !seenPoint)
            {
                seenPoint = true;
            }
            else
            {
                break;
            }
        }
        digitEnd = i;
        if (digits == 0)
        {
            return false;
        }
        long exponent = 0;
        if (i < raw.Length && raw[i] is 'e' or 'E')
        {
            i++;
            var exponentNegative = false;
            if (i < raw.Length && raw[i] is '+' or '-')
            {
                exponentNegative = raw[i] == '-';
                i++;
            }
            var exponentDigits = 0;
            for (; i < raw.Length && raw[i] is >= '0' and <= '9'; i++)
            {
                exponent = (exponent * 10) + (raw[i] - '0');
                exponentDigits++;
                if (exponent > int.MaxValue)
                {
                    return false;
                }
            }
            if (exponentDigits == 0)
            {
                return false;
            }
            if (exponentNegative)
            {
                exponent = -exponent;
            }
        }
        if (i != raw.Length)
        {
            return false;
        }
        var scaleValue = fraction - exponent;
        if (scaleValue is > int.MaxValue or < int.MinValue)
        {
            return false;
        }
        scale = (int)scaleValue;
        return true;
    }
}
