using System.Globalization;
using System.Numerics;
using System.Text;

namespace Yudao.Framework.Common.Util;

/// <summary>
/// Java <c>java.math.BigDecimal</c> 的值：无标度整数 × 10^-标度，精度与范围不受 .NET decimal（96 位整数、0～28 位小数）限制。
/// 查询参数按 JDK 17 <c>new BigDecimal(String)</c> 解析得到（<c>Web/SpringConversion.TryParseBigDecimal</c>），无标度整数与标度
/// 与 Java 相同（<c>12.50</c> 为 1250、标度 2，<c>1e2</c> 为 1、标度 -2），所以 <see cref="ToString"/> 与 Java <c>toString</c> 逐字相同。
/// </summary>
public readonly record struct BigDecimal(BigInteger Unscaled, int Scale)
{
    private static readonly BigInteger DecimalLimit = BigInteger.One << 96;

    /// <summary>
    /// 数值不变地放进 decimal：标度在 0～28 且无标度整数小于 2^96 时原样（保留末尾的 0）；否则只去掉放不下的那部分末尾 0、负标度乘开后再判断。
    /// 0 只在标度 0～28 时转换（Java 的 <c>0E-20000</c> 按原标度传给数据库，见 <c>Db/BigDecimalConditions</c>）。
    /// </summary>
    public bool TryToDecimal(out decimal value)
    {
        value = 0;
        var negative = Unscaled.Sign < 0;
        var mantissa = BigInteger.Abs(Unscaled);
        long scale = Scale;
        if (mantissa.IsZero)
        {
            if (scale is < 0 or > 28)
            {
                return false;
            }
            value = new decimal(0, 0, 0, false, (byte)scale);
            return true;
        }
        if (scale is < 0 or > 28 || mantissa >= DecimalLimit)
        {
            // 先按位数估出至少要去掉的末尾 0（少估 1 位，2^96 有 29 位），整除 10^k 一次完成；逐位除十在长串末尾 0 时是平方级
            // （33144e8 评审 R1-GLM-05：8000 个末尾 0 约 32 ms、13.5 MB）。余下最多一两位再逐位去掉
            if (scale > 0)
            {
                var estimated = (long)Math.Floor(BigInteger.Log10(mantissa)) + 1;
                var removable = Math.Min(scale, Math.Max(scale - 28, estimated - 30));
                if (removable > 0)
                {
                    var quotient = BigInteger.DivRem(mantissa, BigInteger.Pow(10, (int)removable), out var remainder);
                    if (!remainder.IsZero)
                    {
                        return false;
                    }
                    mantissa = quotient;
                    scale -= removable;
                }
            }
            while ((scale > 28 || mantissa >= DecimalLimit) && scale > 0 && mantissa % 10 == 0)
            {
                mantissa /= 10;
                scale--;
            }
            if (scale < 0)
            {
                if (scale < -29)
                {
                    return false;
                }
                mantissa *= BigInteger.Pow(10, (int)-scale);
                scale = 0;
            }
            if (scale > 28 || mantissa >= DecimalLimit)
            {
                return false;
            }
        }
        var bytes = new byte[12];
        mantissa.TryWriteBytes(bytes, out _, isUnsigned: true);
        value = new decimal(BitConverter.ToInt32(bytes, 0), BitConverter.ToInt32(bytes, 4), BitConverter.ToInt32(bytes, 8), negative, (byte)scale);
        return true;
    }

    /// <summary>
    /// JDK 17 <c>BigDecimal#toString</c>：标度不小于 0 且调整指数（标度取负加位数减 1）不小于 -6 时为普通写法，否则为科学计数法
    /// （一位整数、其余数字作小数，<c>E</c> 后正数带 <c>+</c>，调整指数为 0 时不写 <c>E</c>）。
    /// </summary>
    public override string ToString()
    {
        var digits = BigInteger.Abs(Unscaled).ToString(CultureInfo.InvariantCulture);
        var text = new StringBuilder(digits.Length + 16);
        if (Unscaled.Sign < 0)
        {
            text.Append('-');
        }
        var adjusted = -(long)Scale + (digits.Length - 1);
        if (Scale >= 0 && adjusted >= -6)
        {
            var pad = Scale - digits.Length;
            if (Scale == 0)
            {
                text.Append(digits);
            }
            else if (pad >= 0)
            {
                text.Append("0.").Append('0', pad).Append(digits);
            }
            else
            {
                text.Append(digits, 0, -pad).Append('.').Append(digits, -pad, Scale);
            }
            return text.ToString();
        }
        text.Append(digits[0]);
        if (digits.Length > 1)
        {
            text.Append('.').Append(digits, 1, digits.Length - 1);
        }
        if (adjusted != 0)
        {
            text.Append('E');
            if (adjusted > 0)
            {
                text.Append('+');
            }
            text.Append(adjusted.ToString(CultureInfo.InvariantCulture));
        }
        return text.ToString();
    }

    /// <summary>
    /// JDK 17 <c>BigDecimal#toPlainString</c>（不用科学计数法；0 的负标度为 <c>0</c>）。结果超过 <paramref name="maxLength"/> 个字符时
    /// 不展开、抛出 <see cref="InvalidOperationException"/>（Java 没有上限，<c>1e2147483647</c> 这类值会尝试写出约 2^31 个字符）。
    /// </summary>
    public string ToPlainString(int maxLength)
    {
        var digits = BigInteger.Abs(Unscaled).ToString(CultureInfo.InvariantCulture);
        var sign = Unscaled.Sign < 0 ? "-" : "";
        if (Scale == 0)
        {
            // 标度 0 同样受上限约束（33144e8 评审 R1-GLM-05：修订前 12345 在上限 4 时原样返回）
            Check(sign.Length + digits.Length, maxLength);
            return sign + digits;
        }
        if (Scale < 0)
        {
            if (Unscaled.IsZero)
            {
                return "0";
            }
            Check(sign.Length + digits.Length - (long)Scale, maxLength);
            return sign + digits + new string('0', -Scale);
        }
        var point = digits.Length - Scale;
        Check(sign.Length + Math.Max(digits.Length, (long)Scale + 1) + 1, maxLength);
        if (point > 0)
        {
            return sign + digits[..point] + "." + digits[point..];
        }
        return sign + "0." + new string('0', -point) + digits;
    }

    private static void Check(long length, int maxLength)
    {
        if (length > maxLength)
        {
            throw new InvalidOperationException($"BigDecimal 不带指数的文本有 {length} 个字符，超过上限 {maxLength}");
        }
    }
}
