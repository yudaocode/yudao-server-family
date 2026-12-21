using System.Text;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// 一个合法的顶层表单部件（Tomcat 认定）：<see cref="Name"/> 已按 String#trim 去空白，<see cref="IsFile"/> 为真表示带
/// <c>filename</c> 参数（包括没有值、空值）。
/// </summary>
internal readonly record struct FormDataDisposition(string Name, bool IsFile);

/// <summary>
/// Tomcat 10.1.55 对 multipart 部件 <c>Content-Disposition</c> 的解析：<c>FileUploadBase#getFieldName</c>、<c>#getFileName</c> 与
/// <c>ParameterParser</c>（<c>setLowerCaseNames(true)</c>），不按 RFC 严格语法，格式不规范的头也不会让整个请求失败。
/// 同 Go <c>formDataPart</c>、<c>tomcatParams</c>。
/// </summary>
internal static class TomcatDisposition
{
    /// <summary>
    /// 只有以 <c>form-data</c> 开头（不区分大小写，前缀匹配）且带 <c>name</c> 参数（有值）的部件是表单部件，否则返回 false，
    /// Tomcat 跳过这个部件（不是参数也不是文件，不计部件数）。带 <c>filename</c> 参数（包括没有值、空值）时是文件部件，
    /// Tomcat 的 <c>ApplicationPart#getSubmittedFileName</c> 对存在而为空的 filename 返回空串，不是 null，所以不当参数。
    /// </summary>
    public static bool TryParseFormData(string disposition, out FormDataDisposition result)
    {
        result = default;
        if (!disposition.StartsWith("form-data", StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }
        var parameters = Parse(disposition);
        if (!parameters.TryGetValue("name", out var name) || name is null)
        {
            return false;
        }
        result = new FormDataDisposition(StringUtils.Trim(name), parameters.ContainsKey("filename"));
        return true;
    }

    /// <summary>
    /// ParameterParser#parse(text, ';')：
    /// <list type="bullet">
    /// <item>名称到 <c>=</c> 或 <c>;</c> 为止，值到不在引号内的 <c>;</c> 为止（<c>\</c> 转义引号，转义符原样保留）；</item>
    /// <item>名称、值都按 Character#isWhitespace 去掉首尾空白，值首尾都是 <c>"</c> 时去掉这对引号；空串视为没有值（null）；</item>
    /// <item>名称以 <c>*</c> 结尾时按 RFC 2231 解码值并去掉 <c>*</c>，否则按 RFC 2047 解码值（MimeUtility#decodeText），字符集不支持时保留原值；</item>
    /// <item>名称转小写，同名参数后出现的覆盖先出现的；没有 <c>=</c> 的名称值为 null（键存在）。</item>
    /// </list>
    /// </summary>
    public static Dictionary<string, string?> Parse(string text)
    {
        var parameters = new Dictionary<string, string?>(StringComparer.Ordinal);
        for (var pos = 0; pos < text.Length;)
        {
            var start = pos;
            while (pos < text.Length && text[pos] != '=' && text[pos] != ';')
            {
                pos++;
            }
            var name = Token(text, start, pos, false);
            string? value = null;
            if (pos < text.Length && text[pos] == '=')
            {
                pos++;
                start = pos;
                var quoted = false;
                var escaped = false;
                while (pos < text.Length)
                {
                    var ch = text[pos];
                    if (!quoted && ch == ';')
                    {
                        break;
                    }
                    if (!escaped && ch == '"')
                    {
                        quoted = !quoted;
                    }
                    escaped = !escaped && ch == '\\';
                    pos++;
                }
                value = Token(text, start, pos, true);
                if (value is not null)
                {
                    var decoded = name is not null && name.EndsWith('*') ? Rfc2231Decode(value) : MimeDecodeText(value);
                    if (decoded is not null)
                    {
                        value = decoded;
                    }
                }
            }
            if (pos < text.Length && text[pos] == ';')
            {
                pos++;
            }
            if (name is not null)
            {
                var key = name.EndsWith('*') ? name[..^1] : name;
                parameters[key.ToLowerInvariant()] = value;
            }
        }
        return parameters;
    }

    private static string? Token(string text, int begin, int end, bool unquote)
    {
        while (begin < end && StringUtils.IsJavaWhitespace(text[begin]))
        {
            begin++;
        }
        while (end > begin && StringUtils.IsJavaWhitespace(text[end - 1]))
        {
            end--;
        }
        if (unquote && end - begin >= 2 && text[begin] == '"' && text[end - 1] == '"')
        {
            begin++;
            end--;
        }
        return end <= begin ? null : text[begin..end];
    }

    /// <summary>
    /// RFC2231Utility#decodeText：<c>字符集'语言'百分号编码</c>；没有两个 <c>'</c> 时原样返回。百分号后的非十六进制字符按 0 处理，
    /// 结尾不完整的 <c>%</c> 序列丢弃，其它字符取 UTF-16 码元的低 8 位（与 Tomcat 一致）。字符集不支持时返回 null，调用方保留原值。
    /// </summary>
    public static string? Rfc2231Decode(string text)
    {
        var first = text.IndexOf('\'', StringComparison.Ordinal);
        if (first < 0)
        {
            return text;
        }
        var second = text.IndexOf('\'', first + 1);
        if (second < 0)
        {
            return text;
        }
        var encoded = text[(second + 1)..];
        var data = new List<byte>(encoded.Length);
        for (var i = 0; i < encoded.Length;)
        {
            var unit = encoded[i];
            i++;
            if (unit != '%')
            {
                data.Add((byte)(unit & 0xFF));
                continue;
            }
            if (i > encoded.Length - 2)
            {
                break;
            }
            data.Add((byte)((HexNibble(encoded[i]) << 4) | HexNibble(encoded[i + 1])));
            i += 2;
        }
        return JavaCharsets.Decode(data.ToArray(), text[..first]);
    }

    private static int HexNibble(char unit) => Math.Max(JavaCharsets.HexValue((char)(unit & 0x7F)), 0);

    private enum WordStatus
    {
        Decoded,
        NotEncodedWord,
        Unsupported,
    }

    private static bool IsMimeSpace(char c) => c is ' ' or '\t' or '\r' or '\n';

    /// <summary>
    /// MimeUtility#decodeText：含 <c>=?</c> 时按空白（空格、制表、回车、换行）切词，<c>=?</c> 开头的词按 RFC 2047 解码；相邻两个
    /// 编码字之间的空白丢弃，其它空白保留。编码字格式不对时当普通词；编码不支持或解码失败时返回 null，调用方保留整个原值
    /// （Tomcat 捕获 UnsupportedEncodingException 后保留原值）。
    /// </summary>
    public static string? MimeDecodeText(string text)
    {
        if (!text.Contains("=?", StringComparison.Ordinal))
        {
            return text;
        }
        var output = new StringBuilder();
        var startSpace = -1;
        var endSpace = -1;
        var previousEncoded = false;
        for (var offset = 0; offset < text.Length;)
        {
            if (IsMimeSpace(text[offset]))
            {
                startSpace = offset;
                while (offset < text.Length)
                {
                    if (!IsMimeSpace(text[offset]))
                    {
                        endSpace = offset;
                        break;
                    }
                    offset++;
                }
                continue;
            }
            var wordStart = offset;
            while (offset < text.Length && !IsMimeSpace(text[offset]))
            {
                offset++;
            }
            var word = text[wordStart..offset];
            if (word.StartsWith("=?", StringComparison.Ordinal))
            {
                var status = DecodeEncodedWord(word, out var decoded);
                if (status == WordStatus.Unsupported)
                {
                    return null;
                }
                if (status == WordStatus.Decoded)
                {
                    if (!previousEncoded && startSpace != -1)
                    {
                        output.Append(text, startSpace, endSpace - startSpace);
                        startSpace = -1;
                    }
                    previousEncoded = true;
                    output.Append(decoded);
                    continue;
                }
            }
            if (startSpace != -1)
            {
                output.Append(text, startSpace, endSpace - startSpace);
                startSpace = -1;
            }
            previousEncoded = false;
            output.Append(word);
        }
        return output.ToString();
    }

    /// <summary>
    /// MimeUtility#decodeWord：<c>=?字符集?B 或 Q?编码文本?=</c>，<c>?=</c> 之后的字符忽略。Base64 非法时 Java 抛出未捕获的
    /// IllegalArgumentException，这里按不支持处理（保留原值）。
    /// </summary>
    private static WordStatus DecodeEncodedWord(string word, out string decoded)
    {
        decoded = "";
        var charsetEnd = word.IndexOf('?', 2);
        if (charsetEnd < 0)
        {
            return WordStatus.NotEncodedWord;
        }
        var encodingEnd = word.IndexOf('?', charsetEnd + 1);
        if (encodingEnd < 0)
        {
            return WordStatus.NotEncodedWord;
        }
        var textEnd = word.IndexOf("?=", encodingEnd + 1, StringComparison.Ordinal);
        if (textEnd < 0)
        {
            return WordStatus.NotEncodedWord;
        }
        var encoded = word[(encodingEnd + 1)..textEnd];
        if (encoded.Length == 0)
        {
            return WordStatus.Decoded;
        }
        var data = word[(charsetEnd + 1)..encodingEnd] switch
        {
            "B" => DecodeBase64(encoded),
            "Q" => QuotedPrintableDecode(encoded),
            _ => null,
        };
        if (data is null)
        {
            return WordStatus.Unsupported;
        }
        var charset = word[2..charsetEnd].ToLowerInvariant();
        if (charset is "utf-8" or "utf8")
        {
            charset = "utf-8";
        }
        else if (charset is "us-ascii" or "x-us-ascii")
        {
            // MimeUtility 的 MIME2JAVA 把 us-ascii 映射成 ISO-8859-1
            charset = "iso-8859-1";
        }
        var text = JavaCharsets.Decode(data, charset);
        if (text is null)
        {
            return WordStatus.Unsupported;
        }
        decoded = text;
        return WordStatus.Decoded;
    }

    /// <summary>
    /// 长度是 4 的倍数时按标准 Base64（可带填充），否则按无填充的 Base64；非法时返回 null。
    /// </summary>
    private static byte[]? DecodeBase64(string encoded)
    {
        var text = encoded;
        if (encoded.Length % 4 != 0)
        {
            if (encoded.Contains('=', StringComparison.Ordinal) || encoded.Length % 4 == 1)
            {
                return null;
            }
            text = encoded + new string('=', 4 - (encoded.Length % 4));
        }
        try
        {
            return Convert.FromBase64String(text);
        }
        catch (FormatException)
        {
            return null;
        }
    }

    /// <summary>
    /// Tomcat QuotedPrintableDecoder：<c>_</c> 为空格，<c>=XX</c> 为一个字节，<c>=\r\n</c> 为软换行；非 ASCII 字符先按 US-ASCII
    /// 编码成 <c>?</c>（一个码位一个，代理对算一个）。非法时返回 null。
    /// </summary>
    private static byte[]? QuotedPrintableDecode(string text)
    {
        var data = new List<byte>(text.Length);
        for (var i = 0; i < text.Length; i++)
        {
            var c = text[i];
            if (c >= 0x80)
            {
                if (char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
                {
                    i++;
                }
                data.Add((byte)'?');
            }
            else
            {
                data.Add((byte)c);
            }
        }
        var output = new List<byte>(data.Count);
        for (var i = 0; i < data.Count;)
        {
            var c = data[i];
            i++;
            switch (c)
            {
                case (byte)'_':
                    output.Add((byte)' ');
                    break;
                case (byte)'=':
                    if (i + 1 >= data.Count)
                    {
                        return null;
                    }
                    var b1 = data[i];
                    var b2 = data[i + 1];
                    i += 2;
                    if (b1 == '\r')
                    {
                        if (b2 != '\n')
                        {
                            return null;
                        }
                        break;
                    }
                    var h1 = JavaCharsets.HexValue((char)b1);
                    var h2 = JavaCharsets.HexValue((char)b2);
                    if (h1 < 0 || h2 < 0)
                    {
                        return null;
                    }
                    output.Add((byte)((h1 << 4) | h2));
                    break;
                default:
                    output.Add(c);
                    break;
            }
        }
        return output.ToArray();
    }
}
