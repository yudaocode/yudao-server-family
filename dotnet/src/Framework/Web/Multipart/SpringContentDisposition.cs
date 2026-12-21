using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// Spring 6.2.19 <c>ContentDisposition#parse</c> 在 multipart 部件上的两项用途（<c>StandardMultipartHttpServletRequest#parseRequest</c>
/// 对 Tomcat 接受的每个表单部件调用）：<see cref="IsValid"/> 判断能否解析（失败时整个请求按 MultipartException 报系统异常），
/// <see cref="FileName"/> 取 <c>getFilename()</c>（不为 null 才是 MultipartFile，也是 getOriginalFilename()）。
/// 同 Go <c>springDispositionValid</c>、<c>springFilename</c>，用例来自 Spring 实跑。
/// </summary>
internal static partial class SpringContentDisposition
{
    /// <summary>Spring 识别 RFC 2047 的 Base64 编码字（Java 的 <c>[0-9a-zA-Z-_]</c> 写成 .NET 等价的 <c>[0-9a-zA-Z_-]</c>）。</summary>
    [GeneratedRegex(@"=\?([0-9a-zA-Z_-]+)\?B\?([+/0-9a-zA-Z]+=*)\?=", RegexOptions.CultureInvariant)]
    private static partial Regex Base64Word();

    /// <summary>Spring 识别 RFC 2047 的 quoted-printable 编码字。</summary>
    [GeneratedRegex(@"=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=", RegexOptions.CultureInvariant)]
    private static partial Regex QuotedPrintableWord();

    /// <summary>
    /// 部件的 Content-Disposition 能否被 Spring 解析，只判断会抛异常的情形，不取值：
    /// <list type="bullet">
    /// <item>按不在引号内的 <c>;</c> 切分（<c>\</c> 转义引号），各段 String#trim 后跳过空段；类型之后的每一段必须含 <c>=</c>；</item>
    /// <item>值以 <c>"</c> 开头时必须还有结尾的 <c>"</c>（<c>x="</c> 截取越界）；</item>
    /// <item><c>size</c> 必须是 Long#parseLong 能解析的整数；</item>
    /// <item><c>filename*</c> 带 <c>字符集'语言'</c> 时字符集只能是 UTF-8 或 ISO-8859-1（Assert），否则按 US-ASCII；值里只能有 RFC 5987
    /// attr-char 和 <c>%</c> 加两个 Integer#parseInt(16) 能解析的字符；</item>
    /// <item>先于 <c>filename*</c> 出现的 <c>filename</c> 以 <c>=?</c> 开头时按编码字解码：Base64 按 java.util.Base64 基本解码器的填充规则，
    /// quoted-printable 的 <c>=</c> 之后必须是两个十六进制字符；字符集名首字符须是字母或数字。</item>
    /// </list>
    /// 编码字的字符集只在名称不合法时报错；JDK 不支持的字符集名 Java 同样报错，这里无法逐个判定，按支持处理。
    /// </summary>
    public static bool IsValid(string header)
    {
        var parts = Tokenize(header);
        var filenameSet = false;
        for (var index = 1; index < parts.Count; index++)
        {
            var part = parts[index];
            var eq = part.IndexOf('=', StringComparison.Ordinal);
            if (eq < 0)
            {
                return false;
            }
            var attribute = AttributeName(part[..eq]);
            var value = part[(eq + 1)..];
            if (value.StartsWith('"') && part.EndsWith('"'))
            {
                if (eq + 2 > part.Length - 1)
                {
                    return false;
                }
                value = part[(eq + 2)..^1];
            }
            if (attribute == "filename*")
            {
                if (!Rfc5987Valid(value))
                {
                    return false;
                }
                filenameSet = true;
            }
            else if (attribute == "filename" && !filenameSet)
            {
                if (value.StartsWith("=?", StringComparison.Ordinal) && !EncodedWordsValid(value))
                {
                    return false;
                }
                filenameSet = true;
            }
            else if (attribute == "size" && !long.TryParse(value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out _))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>
    /// <c>ContentDisposition#parse(header).getFilename()</c>（调用方已按 <see cref="IsValid"/> 确认能解析）：
    /// <list type="bullet">
    /// <item>属性名按 <see cref="AttributeName"/>，只认 <c>filename*</c> 与 <c>filename</c>；值以 <c>"</c> 开头且整段以 <c>"</c> 结尾时去掉这对
    /// 引号，否则从 <c>=</c> 之后原样取（<c>filename= "a"</c> 得到 <c> "a"</c>），值不 trim；</item>
    /// <item><c>filename*</c> 总是覆盖之前的文件名（RFC 5987 解码）；<c>filename</c> 只在还没有文件名时取：以 <c>=?</c> 开头时按编码字解码
    /// （先找 Base64 编码字，没有再找 quoted-printable 编码字，只拼接编码字本身，其间与前后的文字丢弃；都没有时原样），否则含 <c>\</c> 时按
    /// 引号对解码（<c>\"</c>、<c>\\</c> 去掉反斜杠，其它保留），再否则原样；</item>
    /// <item>都没有时返回 null。</item>
    /// </list>
    /// 编码字的字符集只支持 UTF-8、ISO-8859-1、US-ASCII 及其别名；其它字符集（如 GBK）Java 照常解码，这里保留原值。
    /// </summary>
    public static string? FileName(string header)
    {
        string? fileName = null;
        var parts = Tokenize(header);
        for (var index = 1; index < parts.Count; index++)
        {
            var part = parts[index];
            var eq = part.IndexOf('=', StringComparison.Ordinal);
            if (eq < 0)
            {
                continue;
            }
            var attribute = AttributeName(part[..eq]);
            var value = part[(eq + 1)..];
            if (value.StartsWith('"') && part.EndsWith('"') && eq + 2 <= part.Length - 1)
            {
                value = part[(eq + 2)..^1];
            }
            if (attribute == "filename*")
            {
                fileName = DecodeRfc5987(value);
            }
            else if (attribute == "filename" && fileName is null)
            {
                fileName = value.StartsWith("=?", StringComparison.Ordinal) ? DecodeEncodedWords(value)
                    : value.Contains('\\', StringComparison.Ordinal) ? DecodeQuotedPairs(value)
                    : value;
            }
        }
        return fileName;
    }

    /// <summary>
    /// ContentDisposition#tokenize：第一段是类型，其余按不在引号内的 <c>;</c> 切分并 trim，空段跳过。
    /// </summary>
    internal static List<string> Tokenize(string header)
    {
        var index = header.IndexOf(';', StringComparison.Ordinal);
        if (index < 0)
        {
            return [StringUtils.Trim(header)];
        }
        var parts = new List<string> { StringUtils.Trim(header[..index]) };
        while (index < header.Length)
        {
            var next = index + 1;
            var quoted = false;
            var escaped = false;
            while (next < header.Length)
            {
                var ch = header[next];
                if (ch == ';' && !quoted)
                {
                    break;
                }
                if (!escaped && ch == '"')
                {
                    quoted = !quoted;
                }
                escaped = !escaped && ch == '\\';
                next++;
            }
            var part = StringUtils.Trim(header[(index + 1)..next]);
            if (part.Length > 0)
            {
                parts.Add(part);
            }
            index = next;
        }
        return parts;
    }

    /// <summary>
    /// ContentDisposition#parse 的属性名：<c>=</c> 之前的原文（不 trim）按 toLowerCase(Locale.ROOT) 转小写。只用来与
    /// <c>filename</c>、<c>filename*</c>、<c>size</c> 比较：含非 ASCII 字符的名称在 Java 里转小写后都不会等于它们（<c>İ</c> 变成带附加点的
    /// i），所以只转换 ASCII 字母，其余原样。
    /// </summary>
    internal static string AttributeName(string name)
    {
        var builder = new StringBuilder(name.Length);
        foreach (var c in name)
        {
            builder.Append(c is >= 'A' and <= 'Z' ? (char)(c + 'a' - 'A') : c);
        }
        return builder.ToString();
    }

    /// <summary>
    /// <c>filename*</c> 的值能否解码（ContentDisposition#parse 的 filename* 分支与 decodeRfc5987Filename）。
    /// </summary>
    private static bool Rfc5987Valid(string value)
    {
        var encoded = value;
        var first = value.IndexOf('\'', StringComparison.Ordinal);
        if (first >= 0)
        {
            var second = value.IndexOf('\'', first + 1);
            if (second >= 0)
            {
                var family = JavaCharsets.Family(StringUtils.Trim(value[..first]));
                if (family is not ("UTF-8" or "ISO-8859-1"))
                {
                    return false;
                }
                encoded = value[(second + 1)..];
            }
        }
        for (var i = 0; i < encoded.Length;)
        {
            var c = encoded[i];
            if (IsAttrChar(c))
            {
                i++;
            }
            else if (c == '%' && i < encoded.Length - 2)
            {
                if (!TryParseHexByte(encoded.AsSpan(i + 1, 2), out _))
                {
                    return false;
                }
                i += 3;
            }
            else
            {
                // 非 ASCII 字符按字符集取字节后都不是 attr-char，同样报错
                return false;
            }
        }
        return true;
    }

    private static bool IsAttrChar(char c) =>
        c is >= '0' and <= '9' or >= 'a' and <= 'z' or >= 'A' and <= 'Z' || "!#$&+-.^_`|~".Contains(c, StringComparison.Ordinal);

    /// <summary>
    /// Integer#parseInt(两个字符, 16)：<c>hh</c>、<c>+h</c>、<c>-h</c> 三种形式（负数结果取低 8 位时 <c>%-1</c> 得到 0xFF）。
    /// </summary>
    private static bool TryParseHexByte(ReadOnlySpan<char> text, out int value)
    {
        value = 0;
        if (text.Length != 2)
        {
            return false;
        }
        if (text[0] is '+' or '-')
        {
            var digit = JavaCharsets.HexValue(text[1]);
            if (digit < 0)
            {
                return false;
            }
            value = text[0] == '-' ? -digit : digit;
            return true;
        }
        var high = JavaCharsets.HexValue(text[0]);
        var low = JavaCharsets.HexValue(text[1]);
        if (high < 0 || low < 0)
        {
            return false;
        }
        value = (high << 4) | low;
        return true;
    }

    /// <summary>
    /// 以 <c>=?</c> 开头的 filename：先找 Base64 编码字，没有再找 quoted-printable 编码字，都没有时原样取值。
    /// </summary>
    private static bool EncodedWordsValid(string value)
    {
        var base64Words = Base64Word().Matches(value);
        if (base64Words.Count > 0)
        {
            foreach (Match word in base64Words)
            {
                if (!CharsetNameValid(word.Groups[1].Value) || !Base64Valid(word.Groups[2].Value))
                {
                    return false;
                }
            }
            return true;
        }
        foreach (Match word in QuotedPrintableWord().Matches(value))
        {
            if (!CharsetNameValid(word.Groups[1].Value))
            {
                return false;
            }
            var text = word.Groups[2].Value;
            for (var i = 0; i < text.Length; i++)
            {
                if (text[i] == '=' && i < text.Length - 2)
                {
                    if (JavaCharsets.HexValue(text[i + 1]) < 0 || JavaCharsets.HexValue(text[i + 2]) < 0)
                    {
                        return false;
                    }
                    i += 2;
                }
            }
        }
        return true;
    }

    /// <summary>Charset#checkName：首字符必须是字母或数字（编码字的正则已限定其余字符）。</summary>
    private static bool CharsetNameValid(string name) => name[0] is >= '0' and <= '9' or >= 'a' and <= 'z' or >= 'A' and <= 'Z';

    /// <summary>
    /// java.util.Base64 基本解码器能否解码（字符已由正则限定为 Base64 字母表加结尾的 <c>=</c>）：没有填充时最后一组不能只有 1 个字符；
    /// 有填充时只能是 2 个字符加 <c>==</c> 或 3 个字符加 <c>=</c>，之后不能再有字符。
    /// </summary>
    private static bool Base64Valid(string text)
    {
        var data = text.TrimEnd('=');
        var pads = text.Length - data.Length;
        return (data.Length % 4) switch
        {
            0 => pads == 0,
            1 => false,
            2 => pads is 0 or 2,
            _ => pads is 0 or 1,
        };
    }

    /// <summary>
    /// ContentDisposition#decodeRfc5987Filename：<c>字符集'语言'编码文本</c>（字符集 trim 后只有 UTF-8、ISO-8859-1），没有两个 <c>'</c> 时整个值按
    /// US-ASCII。attr-char 原样，<c>%XX</c> 按 Integer#parseInt(16) 取低 8 位，最后按字符集解码（非法 UTF-8 与 US-ASCII 的高位字节换成 U+FFFD）。
    /// </summary>
    private static string DecodeRfc5987(string value)
    {
        var charset = "US-ASCII";
        var encoded = value;
        var first = value.IndexOf('\'', StringComparison.Ordinal);
        if (first >= 0)
        {
            var second = value.IndexOf('\'', first + 1);
            if (second >= 0)
            {
                charset = StringUtils.Trim(value[..first]);
                encoded = value[(second + 1)..];
            }
        }
        var data = new List<byte>(encoded.Length);
        for (var i = 0; i < encoded.Length;)
        {
            if (encoded[i] == '%' && i < encoded.Length - 2)
            {
                var number = TryParseHexByte(encoded.AsSpan(i + 1, 2), out var parsed) ? parsed : 0;
                data.Add((byte)(number & 0xFF));
                i += 3;
                continue;
            }
            data.Add((byte)(encoded[i] & 0xFF));
            i++;
        }
        return JavaCharsets.Decode(data.ToArray(), charset) ?? "";
    }

    /// <summary>
    /// 以 <c>=?</c> 开头的 filename：Base64 编码字（java.util.Base64 基本解码器，填充可省）全部解码后拼接；没有时 quoted-printable 编码字
    /// （<c>_</c> 为空格，<c>=XX</c> 为一个字节，末尾不足两个字符的 <c>=</c> 原样）全部解码后拼接；都没有时原值。任一编码字的字符集不支持时返回原值。
    /// </summary>
    private static string DecodeEncodedWords(string value)
    {
        var builder = new StringBuilder();
        var base64Words = Base64Word().Matches(value);
        if (base64Words.Count > 0)
        {
            foreach (Match word in base64Words)
            {
                var text = word.Groups[2].Value.TrimEnd('=');
                var padded = (text.Length % 4) switch
                {
                    2 => text + "==",
                    3 => text + "=",
                    _ => text,
                };
                byte[] data;
                try
                {
                    data = Convert.FromBase64String(padded);
                }
                catch (FormatException)
                {
                    return value;
                }
                if (JavaCharsets.Decode(data, word.Groups[1].Value) is not { } decoded)
                {
                    return value;
                }
                builder.Append(decoded);
            }
            return builder.ToString();
        }
        var quotedWords = QuotedPrintableWord().Matches(value);
        if (quotedWords.Count == 0)
        {
            return value;
        }
        foreach (Match word in quotedWords)
        {
            var text = word.Groups[2].Value;
            var data = new List<byte>(text.Length);
            for (var i = 0; i < text.Length;)
            {
                if (text[i] == '_')
                {
                    data.Add((byte)' ');
                    i++;
                }
                else if (text[i] == '=' && i < text.Length - 2)
                {
                    data.Add((byte)((JavaCharsets.HexValue(text[i + 1]) << 4) | JavaCharsets.HexValue(text[i + 2])));
                    i += 3;
                }
                else
                {
                    data.Add((byte)text[i]);
                    i++;
                }
            }
            if (JavaCharsets.Decode(data.ToArray(), word.Groups[1].Value) is not { } decoded)
            {
                return value;
            }
            builder.Append(decoded);
        }
        return builder.ToString();
    }

    /// <summary>
    /// ContentDisposition#decodeQuotedPairs：<c>\"</c>、<c>\\</c> 去掉反斜杠，<c>\</c> 加其它字符原样，末尾的 <c>\</c> 保留。
    /// </summary>
    private static string DecodeQuotedPairs(string value)
    {
        var builder = new StringBuilder(value.Length);
        for (var i = 0; i < value.Length; i++)
        {
            if (value[i] == '\\' && i + 1 < value.Length)
            {
                i++;
                if (value[i] is not ('"' or '\\'))
                {
                    builder.Append('\\');
                }
            }
            builder.Append(value[i]);
        }
        return builder.ToString();
    }
}
