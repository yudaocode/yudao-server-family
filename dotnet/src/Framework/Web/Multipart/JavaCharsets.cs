using System.Text;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// Java <c>new String(bytes, 字符集名)</c> 在 multipart 头解码里用到的子集：只认 UTF-8、ISO-8859-1、US-ASCII 及其别名。
/// 名称与别名取固定 JDK 17（17.0.17）<c>Charset#aliases()</c> 的全表，ASCII 不区分大小写；其它字符集（Java 能解码 GBK 等）
/// 这里返回 null，调用方保留原值（同 Go <c>decodeCharset</c>）。
/// </summary>
internal static class JavaCharsets
{
    /// <summary>
    /// 字符集名对应的规范名（UTF-8、ISO-8859-1、US-ASCII），其它返回 null。
    /// </summary>
    public static string? Family(string charset)
    {
        foreach (var c in charset)
        {
            if (c >= 0x80)
            {
                return null;
            }
        }
        return charset.ToLowerInvariant() switch
        {
            "utf-8" or "utf8" or "unicode-1-1-utf-8" => "UTF-8",
            "iso-8859-1" or "819" or "8859_1" or "ibm-819" or "ibm819" or "iso8859-1" or "iso8859_1" or "iso_8859-1"
                or "iso_8859-1:1987" or "iso_8859_1" or "cp819" or "csisolatin1" or "iso-ir-100" or "l1" or "latin1" => "ISO-8859-1",
            "us-ascii" or "646" or "ansi_x3.4-1968" or "ansi_x3.4-1986" or "ascii" or "ibm367" or "iso646-us"
                or "iso_646.irv:1991" or "ascii7" or "cp367" or "csascii" or "default" or "iso-ir-6" or "iso_646.irv:1983" or "us" => "US-ASCII",
            _ => null,
        };
    }

    /// <summary>
    /// 按字符集名解码字节；字符集不支持时返回 null。UTF-8 见 <see cref="DecodeUtf8"/>，US-ASCII 的高位字节换成 U+FFFD。
    /// </summary>
    public static string? Decode(byte[] data, string charset)
    {
        switch (Family(charset))
        {
            case "UTF-8":
                return DecodeUtf8(data);
            case "ISO-8859-1":
                return Encoding.Latin1.GetString(data);
            case "US-ASCII":
                var builder = new StringBuilder(data.Length);
                foreach (var b in data)
                {
                    builder.Append(b < 0x80 ? (char)b : '\uFFFD');
                }
                return builder.ToString();
            default:
                return null;
        }
    }

    /// <summary>
    /// 按 Java 解码器的替换方式解码 UTF-8：每个非法序列的「最大有效前缀」（至少 1 个字节）换成一个 U+FFFD，.NET 的解码器遵循同一个规则
    /// （截断的 E4 B8 得到一个）。只有代理码不同：<c>ED A0..BF</c> 连同其后的一个后续字节，JDK 整个换成一个，.NET 逐字节替换。
    /// 不处理 BOM。
    /// </summary>
    public static string DecodeUtf8(ReadOnlySpan<byte> data)
    {
        var builder = new StringBuilder(data.Length);
        while (true)
        {
            var at = 0;
            for (; at < data.Length; at++)
            {
                // 0xED 只会是首字节，在这里断开不影响前后的序列
                var next = data[at..].IndexOf((byte)0xED);
                at = next < 0 ? data.Length : at + next;
                if (at + 1 < data.Length && data[at + 1] is >= 0xA0 and <= 0xBF)
                {
                    break;
                }
            }
            if (at >= data.Length)
            {
                return builder.Append(Encoding.UTF8.GetString(data)).ToString();
            }
            builder.Append(Encoding.UTF8.GetString(data[..at])).Append('\uFFFD');
            data = data[(at + 2)..];
            if (data.Length > 0 && data[0] is >= 0x80 and <= 0xBF)
            {
                data = data[1..];
            }
        }
    }

    /// <summary>十六进制字符的值，不是十六进制字符返回 -1。</summary>
    public static int HexValue(char c) => c switch
    {
        >= '0' and <= '9' => c - '0',
        >= 'a' and <= 'f' => c - 'a' + 10,
        >= 'A' and <= 'F' => c - 'A' + 10,
        _ => -1,
    };
}
