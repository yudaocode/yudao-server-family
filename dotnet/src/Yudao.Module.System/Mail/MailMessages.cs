using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace Yudao.Module.System.Mail;

/// <summary>一封邮件：密送只进 RCPT，不进邮件头。</summary>
internal sealed record MailEnvelope(
    string FromName,
    string From,
    IReadOnlyList<string> To,
    IReadOnlyList<string> Cc,
    IReadOnlyList<string> Bcc,
    string Subject,
    string Html,
    DateTimeOffset Date);

/// <summary>
/// 邮件头的编码与折行、MIME 组装（照 Go <c>system/mail/header.go</c>、<c>smtp.go#buildMessage</c>）。目标是与固定 Java 基线（Hutool 6.0.0-M22 +
/// Angus Mail 2.0.5）发出的邮件头有相同的折行位置：宽度 76、在连续空白的起点折行、地址整个换行并以制表符续行，按 Go 记录的规则独立实现，
/// 没有移植 Jakarta Mail 源码。编码字一律用 UTF-8 的 B 编码（Java 在 ASCII 占多数时选 Q 编码，解码结果相同）。
/// </summary>
internal static class MailMessages
{
    /// <summary>折行的目标宽度（Java 实跑同为 76）。</summary>
    private const int HeaderLineLimit = 76;

    private const string WordPrefix = "=?UTF-8?B?";
    private const string WordSuffix = "?=";

    /// <summary>含控制字符（制表符除外）或非 ASCII 字符时要编码；CR、LF 也编码，避免邮件头注入。</summary>
    internal static bool NeedsEncoding(string text)
    {
        foreach (var c in text)
        {
            if ((c < ' ' && c != '\t') || c >= 0x7f)
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>
    /// 把文本编码成一组不超过 75 个字符的 UTF-8 B 编码字，用空格连接；首个编码字按 used 留出本行已用的宽度。多字节字符不拆开。
    /// </summary>
    internal static string EncodeWords(int used, string text)
    {
        const int overhead = 12; // "=?UTF-8?B?" + "?="
        var bytes = Encoding.UTF8.GetBytes(text);
        var avail = HeaderLineLimit - used;
        var words = new List<string>();
        var start = 0;
        while (start < bytes.Length)
        {
            // 编码后的长度是 overhead + 4*ceil(n/3)，取能放下的最大字节数，再退到字符边界
            var maxBytes = Math.Max((avail - overhead) / 4 * 3, 1);
            var n = Math.Min(maxBytes, bytes.Length - start);
            while (n < bytes.Length - start && n > 0 && !IsRuneStart(bytes[start + n]))
            {
                n--;
            }
            if (n == 0)
            {
                // 单个字符超过可用宽度：整个字符单独成字
                n = 1;
                while (n < bytes.Length - start && !IsRuneStart(bytes[start + n]))
                {
                    n++;
                }
            }
            words.Add(WordPrefix + Convert.ToBase64String(bytes, start, n) + WordSuffix);
            start += n;
            avail = HeaderLineLimit - 1; // 之后的编码字折到以空格开头的新行
        }
        return string.Join(' ', words);
    }

    private static bool IsRuneStart(byte b) => (b & 0xc0) != 0x80;

    /// <summary>
    /// 去掉末尾的空白；本行放不下（已用 used 个字符，宽度 76）时在空白处折行：CRLF 之后保留原来的那个空白字符，新行已用 1 个字符。没有可折的
    /// 空白时余下部分整段保留。调用方保证文本是 ASCII（已编码或不需要编码）。
    /// </summary>
    internal static string FoldText(int used, string text)
    {
        text = text.TrimEnd(' ', '\t', '\r', '\n');
        var builder = new StringBuilder();
        var afterSpace = false;
        while (used + text.Length > HeaderLineLimit)
        {
            var cut = FoldPoint(text, HeaderLineLimit - used, afterSpace);
            if (cut < 0)
            {
                break;
            }
            builder.Append(text, 0, cut).Append("\r\n").Append(text[cut]);
            text = text[(cut + 1)..];
            used = 1;
            afterSpace = true;
        }
        return builder.Append(text).ToString();
    }

    /// <summary>
    /// 折行位置是一段连续空白（空格、制表符）的第一个字符：取位置不超过 width 的最后一个，都超过时取第一个，没有空白时为 -1。afterSpace 表示
    /// text 之前紧挨着空白（那时开头的空白不算新的一段）。
    /// </summary>
    private static int FoldPoint(string text, int width, bool afterSpace)
    {
        var cut = -1;
        for (var i = 0; i < text.Length; i++)
        {
            var space = text[i] is ' ' or '\t';
            if (space && !afterSpace)
            {
                if (i > width && cut >= 0)
                {
                    break;
                }
                cut = i;
                if (i > width)
                {
                    break;
                }
            }
            afterSpace = space;
        }
        return cut;
    }

    /// <summary>主题：需要时编码，再按 <c>Subject: </c> 之后的宽度折行。</summary>
    internal static string SubjectHeader(string subject)
    {
        const int used = 9; // "Subject: "
        return FoldText(used, NeedsEncoding(subject) ? EncodeWords(used, subject) : subject);
    }

    /// <summary>一个地址：没有名称时只有地址（同 Java，不加尖括号）；名称需要编码时用编码字，含 RFC 5322 特殊字符的 ASCII 名称加引号。</summary>
    /// <summary>显示名里需要加引号的字符（RFC 5322 specials）。</summary>
    private static readonly global::System.Buffers.SearchValues<char> PhraseSpecials = global::System.Buffers.SearchValues.Create("()<>@,;:\\\".[]");

    internal static string AddressText(string name, string address)
    {
        if (name.Length == 0)
        {
            return address;
        }
        string phrase;
        if (NeedsEncoding(name))
        {
            phrase = EncodeWords(0, name);
        }
        else if (name.AsSpan().IndexOfAny(PhraseSpecials) >= 0)
        {
            phrase = "\"" + name.Replace("\\", "\\\\", StringComparison.Ordinal).Replace("\"", "\\\"", StringComparison.Ordinal) + "\"";
        }
        else
        {
            phrase = name;
        }
        return phrase + " <" + address + ">";
    }

    /// <summary>
    /// 地址列表：用 <c>, </c> 连接；某个地址（自身先折行）的第一行放不下时，去掉前面逗号后的空格，整个地址换到以制表符开头的新行（制表符按
    /// 8 个字符计宽）。
    /// </summary>
    internal static string AddressList(int used, IReadOnlyList<string> addresses)
    {
        var output = new StringBuilder();
        for (var i = 0; i < addresses.Count; i++)
        {
            if (i > 0)
            {
                output.Append(", ");
                used += 2;
            }
            var text = FoldText(0, addresses[i]);
            var newline = text.IndexOf("\r\n", StringComparison.Ordinal);
            var firstLine = newline < 0 ? text : text[..newline];
            if (used + firstLine.Length > HeaderLineLimit)
            {
                if (output.Length > 0 && output[^1] == ' ')
                {
                    output.Length--;
                }
                output.Append("\r\n\t");
                used = 8;
            }
            output.Append(text);
            used = newline < 0 ? used + text.Length : text.Length - text.LastIndexOf("\r\n", StringComparison.Ordinal) - 2;
        }
        return output.ToString();
    }

    /// <summary>RFC 1123 带数值时区的日期（Go time.RFC1123Z）：<c>Mon, 02 Jan 2006 15:04:05 -0700</c>。</summary>
    internal static string DateHeader(DateTimeOffset date)
    {
        var offset = date.Offset;
        var sign = offset < TimeSpan.Zero ? '-' : '+';
        var abs = offset.Duration();
        return date.ToString("ddd, dd MMM yyyy HH:mm:ss ", CultureInfo.InvariantCulture)
            + sign + abs.Hours.ToString("00", CultureInfo.InvariantCulture) + abs.Minutes.ToString("00", CultureInfo.InvariantCulture);
    }

    /// <summary>
    /// 组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与发件人名称按 RFC 2047 编码，From、
    /// To、Cc、Subject 按上面的规则折行，密送不写进邮件头。
    /// </summary>
    internal static byte[] Build(MailEnvelope envelope, string messageId)
    {
        var boundary = "----=_Part_" + Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(12));
        var builder = new StringBuilder();
        void Header(string name, string value) => builder.Append(name).Append(": ").Append(value).Append("\r\n");
        Header("Date", DateHeader(envelope.Date));
        Header("From", AddressList(6, [AddressText(envelope.FromName, envelope.From)]));
        if (envelope.To.Count > 0)
        {
            Header("To", AddressList(4, envelope.To));
        }
        if (envelope.Cc.Count > 0)
        {
            Header("Cc", AddressList(4, envelope.Cc));
        }
        Header("Message-ID", messageId);
        Header("Subject", SubjectHeader(envelope.Subject));
        Header("MIME-Version", "1.0");
        Header("Content-Type", "multipart/mixed; \r\n\tboundary=\"" + boundary + "\""); // 与 Java 一样把 boundary 折到下一行
        builder.Append("\r\n--").Append(boundary).Append("\r\n");
        Header("Content-Type", "text/html; charset=UTF-8");
        Header("Content-Transfer-Encoding", "base64");
        builder.Append("\r\n");
        var encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(envelope.Html));
        for (var i = 0; i < encoded.Length; i += 76)
        {
            builder.Append(encoded, i, Math.Min(76, encoded.Length - i)).Append("\r\n");
        }
        builder.Append("--").Append(boundary).Append("--\r\n");
        // 邮件头按原样的 UTF-8 写出（发件邮箱来自账号表，可能含非 ASCII 字符），同 Go
        return Encoding.UTF8.GetBytes(builder.ToString());
    }
}
