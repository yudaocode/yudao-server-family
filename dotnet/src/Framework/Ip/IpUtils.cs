using System.Buffers.Binary;
using System.Text;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Ip;

/// <summary>
/// Java <c>IPUtils#getAreaId(String)</c>：ip2region v2 XDB（只含 IPv4，区域字段是 area.csv 的地区编号；原样取自 Java
/// 基线的 resources，内嵌进程序集，见同目录 NOTICE），查询移植自 ip2region 2.7.0 的 <c>Searcher</c>。
/// </summary>
public static class IpUtils
{
    private const int HeaderLength = 256;
    private const int VectorIndexCols = 256;
    private const int VectorIndexSize = 8;
    private const int SegmentIndexSize = 14;

    private static readonly int[] ShiftIndex = [24, 16, 8, 0];

    private static readonly Lazy<byte[]> Xdb = new(() =>
    {
        using var stream = typeof(IpUtils).Assembly.GetManifestResourceStream("Yudao.Framework.Ip.ip2region.xdb")
            ?? throw new InvalidOperationException("缺少嵌入资源 ip2region.xdb");
        using var buffer = new MemoryStream();
        stream.CopyTo(buffer);
        return buffer.ToArray();
    });

    /// <summary>
    /// JDK 17 <c>Character#digit(c, 10)</c> 认可的 BMP 十进制数字：37 段、每段 10 个连续码点，这里是各段 0 的码点
    /// （单测 testdata/digits-jdk17.txt 为 JDK 17.0.17 的枚举结果）。不用 .NET 的 Unicode 数据，它的版本比 JDK 17 新。
    /// </summary>
    internal static readonly char[] JavaDigitZeros =
    [
        '\u0030', '\u0660', '\u06F0', '\u07C0', '\u0966', '\u09E6', '\u0A66', '\u0AE6', '\u0B66',
        '\u0BE6', '\u0C66', '\u0CE6', '\u0D66', '\u0DE6', '\u0E50', '\u0ED0', '\u0F20', '\u1040',
        '\u1090', '\u17E0', '\u1810', '\u1946', '\u19D0', '\u1A80', '\u1A90', '\u1B50', '\u1BB0',
        '\u1C40', '\u1C50', '\uA620', '\uA8D0', '\uA900', '\uA9D0', '\uA9F0', '\uAA50', '\uABF0',
        '\uFF10',
    ];

    /// <summary>
    /// 按 Java <c>String#trim</c> 去掉首尾不大于 U+0020 的字符（U+00A0、U+2003 等保留），经 <c>Searcher#search(String)</c>
    /// 查到区域字段后按 <c>Integer#parseInt</c> 解析。IP 不合法（含 IPv6）、查不到或区域不是整数时抛
    /// <see cref="IpLookupException"/>，文案同 Java 对应异常（Java 由 GlobalExceptionHandler 按系统异常处理）。
    /// </summary>
    public static int GetAreaId(string ip)
    {
        var value = CheckIp(StringUtils.Trim(ip));
        var region = Search(value)
            ?? throw new IpLookupException(true, "Cannot parse null string");
        return ParseJavaInt(region) ?? throw NumberFormat(region);
    }

    /// <summary>
    /// <c>Searcher#checkIP</c>：按 <c>.</c> 拆分（<c>String#split</c> 丢弃末尾的空串），必须是 4 段；每段按
    /// <c>Integer#parseInt</c> 解析，大于 255 报错，负数不拦截（按 long 左移后截取低 32 位）。
    /// </summary>
    internal static uint CheckIp(string ip)
    {
        var parts = new List<string>(ip.Split('.'));
        if (parts.Count > 1)
        {
            while (parts.Count > 0 && parts[^1].Length == 0)
            {
                parts.RemoveAt(parts.Count - 1);
            }
        }
        if (parts.Count != 4)
        {
            throw new IpLookupException(false, $"invalid ip address `{ip}`");
        }
        long value = 0;
        for (var i = 0; i < parts.Count; i++)
        {
            var part = parts[i];
            var n = ParseJavaInt(part) ?? throw NumberFormat(part);
            if (n > 255)
            {
                throw new IpLookupException(false, $"ip part `{part}` should be less then 256");
            }
            value |= (long)n << ShiftIndex[i];
        }
        return (uint)(value & 0xFFFFFFFF);
    }

    private static IpLookupException NumberFormat(string text) =>
        new(true, $"For input string: \"{text}\"");

    /// <summary><c>Searcher#search(long)</c>：按向量索引定位段索引区间，再二分查找；找不到时为 null。</summary>
    private static string? Search(uint ip)
    {
        var xdb = Xdb.Value.AsSpan();
        var il0 = (int)((ip >> 24) & 0xFF);
        var il1 = (int)((ip >> 16) & 0xFF);
        var index = HeaderLength + (il0 * VectorIndexCols * VectorIndexSize) + (il1 * VectorIndexSize);
        var start = BinaryPrimitives.ReadInt32LittleEndian(xdb[index..]);
        var end = BinaryPrimitives.ReadInt32LittleEndian(xdb[(index + 4)..]);
        int low = 0, high = (end - start) / SegmentIndexSize;
        while (low <= high)
        {
            var middle = (low + high) >> 1;
            var offset = start + (middle * SegmentIndexSize);
            if (ip < BinaryPrimitives.ReadUInt32LittleEndian(xdb[offset..]))
            {
                high = middle - 1;
            }
            else if (ip > BinaryPrimitives.ReadUInt32LittleEndian(xdb[(offset + 4)..]))
            {
                low = middle + 1;
            }
            else
            {
                var length = BinaryPrimitives.ReadUInt16LittleEndian(xdb[(offset + 8)..]);
                var pointer = (int)BinaryPrimitives.ReadUInt32LittleEndian(xdb[(offset + 10)..]);
                return Encoding.UTF8.GetString(xdb.Slice(pointer, length));
            }
        }
        return null;
    }

    internal static int JavaDigit(char c)
    {
        foreach (var zero in JavaDigitZeros)
        {
            if (c >= zero && c < zero + 10)
            {
                return c - zero;
            }
        }
        return -1;
    }

    /// <summary>
    /// JDK 17 <c>Integer#parseInt(s, 10)</c>：可带一个 <c>+</c>、<c>-</c>，数字按 JDK 17 的 <c>Character#digit</c>
    /// （BMP 外的字符是代理对，不是数字），超出 int 范围失败。与 Java 一样按负数累加。
    /// </summary>
    internal static int? ParseJavaInt(string text)
    {
        var negative = false;
        var index = 0;
        if (text.Length > 0 && text[0] < '0')
        {
            switch (text[0])
            {
                case '-':
                    negative = true;
                    break;
                case '+':
                    break;
                default:
                    return null;
            }
            index = 1;
        }
        if (index >= text.Length)
        {
            return null;
        }
        long limit = negative ? int.MinValue : -int.MaxValue;
        long result = 0;
        for (; index < text.Length; index++)
        {
            var digit = JavaDigit(text[index]);
            if (digit < 0)
            {
                return null;
            }
            result = (result * 10) - digit;
            if (result < limit)
            {
                return null;
            }
        }
        return (int)(negative ? result : -result);
    }
}

/// <summary>
/// IP 查询失败，文案同 Java。<see cref="IsNumberFormat"/> 区分 Java 抛出的异常类型：<c>checkIP</c> 的段数与取值上限是
/// <c>Exception</c>，其余是 <c>NumberFormatException</c>。调用方不捕获，按系统异常处理。
/// </summary>
public sealed class IpLookupException(bool isNumberFormat, string message) : Exception(message)
{
    public bool IsNumberFormat { get; } = isNumberFormat;
}
