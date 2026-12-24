using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Text;
using System.Text.RegularExpressions;
using Xunit;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Mail;

namespace Yudao.UnitTests.Mail;

/// <summary>
/// 邮件的格式与 Java 语义：Hutool Validator.isEmail、Jsoup 1.24.1 的输出（两份 Java 实跑样本与 Go <c>system/mail/testdata</c> 同一份）、
/// 收件人列、标题反转义、邮件头折行（期望值取自 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的 DATA）。用例转写自 Go email_test.go、
/// jsoup_test.go、smtp_test.go 与 service_test.go。
/// </summary>
public class MailFormatTests
{
    private static string TestData(string name) => Path.Combine(AppContext.BaseDirectory, "Mail", "testdata", name);

    /// <summary>还原探针输入：<c>\uXXXX</c> 为一个 UTF-16 码元（样本里没有代理对）。</summary>
    private static string UnescapeProbe(string text)
    {
        var builder = new StringBuilder();
        for (var i = 0; i < text.Length; i++)
        {
            if (text[i] == '\\' && i + 5 < text.Length && text[i + 1] == 'u')
            {
                builder.Append((char)int.Parse(text.AsSpan(i + 2, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                i += 5;
                continue;
            }
            builder.Append(text[i]);
        }
        return builder.ToString();
    }

    /// <summary>期望值来自 Hutool 5.8.48 Validator.isEmail 实跑（JDK 17）。</summary>
    [Fact]
    public void IsEmailMatchesHutool()
    {
        var count = 0;
        var valid = 0;
        var mismatches = new List<string>();
        foreach (var line in File.ReadLines(TestData("hutool_is_email.tsv"), Encoding.UTF8))
        {
            var tab = line.IndexOf('\t', StringComparison.Ordinal);
            Assert.True(tab > 0, $"格式不正确：{line}");
            var want = line[..tab] == "true";
            var value = UnescapeProbe(line[(tab + 1)..]);
            if (MailTemplateParams.IsEmail(value) != want)
            {
                mismatches.Add(value);
            }
            count++;
            valid += want ? 1 : 0;
        }
        Assert.Empty(mismatches);
        Assert.Equal((5039, 279), (count, valid));
        Assert.False(MailTemplateParams.IsEmail(null));
    }

    /// <summary>Jsoup 1.24.1 实跑样本（base64(输入) TAB base64(输出)，字符串按 WTF-8 存放）逐字节一致。</summary>
    [Fact]
    public void JsoupFormatMatchesJava()
    {
        using var file = File.OpenRead(TestData("jsoup_cases.tsv.gz"));
        using var gzip = new GZipStream(file, CompressionMode.Decompress);
        using var reader = new StreamReader(gzip, Encoding.ASCII);
        var total = 0;
        var mismatches = new List<int>();
        while (reader.ReadLine() is { } line)
        {
            var parts = line.Split('\t');
            Assert.Equal(2, parts.Length);
            total++;
            var input = DecodeWtf8(Convert.FromBase64String(parts[0]));
            var want = DecodeWtf8(Convert.FromBase64String(parts[1]));
            if (!string.Equals(Jsoup.FormatHtml(input), want, StringComparison.Ordinal))
            {
                mismatches.Add(total);
            }
        }
        Assert.Equal(8743, total);
        Assert.Empty(mismatches);
    }

    /// <summary>样本里的字符串按 UTF-8 存放；孤立代理项（ED A0..BF 80..BF）按 WTF-8 还原成单个 UTF-16 码元。</summary>
    private static string DecodeWtf8(byte[] b)
    {
        var builder = new StringBuilder(b.Length);
        var i = 0;
        while (i < b.Length)
        {
            int c = b[i];
            if (c < 0x80)
            {
                builder.Append((char)c);
                i++;
            }
            else if (c is >= 0xC2 and <= 0xDF && i + 1 < b.Length && (b[i + 1] & 0xC0) == 0x80)
            {
                builder.Append((char)(((c & 0x1F) << 6) | (b[i + 1] & 0x3F)));
                i += 2;
            }
            else if (c is >= 0xE0 and <= 0xEF && i + 2 < b.Length && (b[i + 1] & 0xC0) == 0x80 && (b[i + 2] & 0xC0) == 0x80)
            {
                builder.Append((char)(((c & 0x0F) << 12) | ((b[i + 1] & 0x3F) << 6) | (b[i + 2] & 0x3F)));
                i += 3;
            }
            else if (c is >= 0xF0 and <= 0xF4 && i + 3 < b.Length && (b[i + 1] & 0xC0) == 0x80 && (b[i + 2] & 0xC0) == 0x80
                     && (b[i + 3] & 0xC0) == 0x80)
            {
                builder.Append(char.ConvertFromUtf32(((c & 0x07) << 18) | ((b[i + 1] & 0x3F) << 12) | ((b[i + 2] & 0x3F) << 6) | (b[i + 3] & 0x3F)));
                i += 4;
            }
            else
            {
                builder.Append('\uFFFD');
                i++;
            }
        }
        return builder.ToString();
    }

    [Fact]
    public void SplitMailsTrimsLikeHutool()
    {
        Assert.Equal(["a@b.c", "x@y.z"], MailTemplateParams.SplitMails(" a@b.c ,,\u3000x@y.z ,")!);
        Assert.Empty(MailTemplateParams.SplitMails("")!);
        Assert.Null(MailTemplateParams.SplitMails(null));
        // U+200C、U+180E 按 Hutool CharUtil.isBlankChar 去掉；U+0085、U+200B 不算空白
        Assert.Equal(["a@b.c", "\u0085p@q.r\u200b"], MailTemplateParams.SplitMails("\u200c\u180ea@b.c\u200c,\u0085p@q.r\u200b")!);
    }

    [Fact]
    public void AddValidKeepsFirstOrderAndDropsInvalid()
    {
        var target = new MailAddressSet();
        // 去重按 String#equals：大小写不同算两个地址（Java LinkedHashSet<String> 相同）
        target.AddValid(["b@x.com", null, "bad", "a@x.com", "b@x.com", "", "A@x.com"]);
        target.AddValid(null);
        target.AddValid(["a@x.com", "c@x.com"]);
        Assert.Equal(["b@x.com", "a@x.com", "A@x.com", "c@x.com"], target.Items);
    }

    /// <summary>
    /// 名单很长时去重保持线性：10 万个不同地址各出现两次（第二遍倒序），结果是第一遍的顺序。按 List.Contains 去重要比较约 150 亿次，
    /// 这里在几十毫秒内完成；时限留足余量，只为挡住回到平方复杂度。
    /// </summary>
    [Fact]
    public void AddValidIsLinearForLongLists()
    {
        var mails = Enumerable.Range(0, 100_000).Select(i => "u" + i.ToString(CultureInfo.InvariantCulture) + "@x.com").ToList();
        var target = new MailAddressSet();
        var watch = Stopwatch.StartNew();
        target.AddValid(mails);
        target.AddValid(Enumerable.Reverse(mails).Select(m => (string?)m));
        watch.Stop();
        Assert.Equal(mails, target.Items);
        Assert.True(watch.Elapsed < TimeSpan.FromSeconds(10), watch.Elapsed.ToString());
    }

    [Fact]
    public void ParseTitleAndContentParams() =>
        Assert.Equal(["a", "b", "a", "c", "d"], MailTemplateParams.ParseTitleAndContent("{a}{b}{a}", "{c}{b}{c}{d}"));

    [Fact]
    public void FormatTitleUnescapesInOrder() =>
        // 依次替换：&amp;lt; 先成 &lt; 再成 <；&nbsp; 为普通空格
        Assert.Equal("<b> '\"", MailTemplateParams.FormatTitle("&amp;lt;b&gt;&nbsp;&#39;&quot;", JsonValue.ParseFirst("{}")));

    [Fact]
    public void SmtpAccountDefaults()
    {
        var account = new MailAccountDO
        {
            Mail = "sender@example.com",
            Username = " \u3000",
            Password = "p",
            Host = "",
            Port = 25,
            Timeout = 0,
        };
        var smtp = MailService.SmtpAccountOf(account);
        Assert.Equal(("smtp.example.com", "sender@example.com"), (smtp.Host, smtp.Username));
        account.Host = "mail.local";
        account.Username = "u";
        smtp = MailService.SmtpAccountOf(account);
        Assert.Equal(("mail.local", "u"), (smtp.Host, smtp.Username));
    }

    /// <summary>端口只有 -1 换成默认端口，其余原样（Angus Mail 2.0.5 SMTPTransport#protocolConnect）。</summary>
    [Theory]
    [InlineData(-1, false, 25)]
    [InlineData(-1, true, 465)]
    [InlineData(-2, false, -2)]
    [InlineData(0, true, 0)]
    [InlineData(587, true, 587)]
    public void SmtpPortDefaults(int port, bool ssl, int want)
    {
        var account = new MailAccountDO { Mail = "sender@example.com", Username = "u", Password = "p", Host = "mail.local", Port = port, SslEnable = ssl };
        Assert.Equal(want, MailService.SmtpAccountOf(account).Port);
    }

    [Theory]
    [InlineData("mail-host.example", "@mail-host.example>")]
    [InlineData("", "@localhost>")]
    [InlineData("bad_host", "@localhost>")]
    [InlineData("主机", "@localhost>")]
    public void NewMessageIdFallsBackToLocalhost(string host, string suffix)
    {
        var id = MailSmtp.NewMessageId(host);
        Assert.StartsWith("<", id, StringComparison.Ordinal);
        Assert.EndsWith(suffix, id, StringComparison.Ordinal);
        Assert.Matches("^<[0-9a-f]{32}@", id);
    }

    [Fact]
    public void NewMessageIdFitsColumn()
    {
        Assert.EndsWith("@" + new string('a', 220) + ">", MailSmtp.NewMessageId(new string('a', 220)), StringComparison.Ordinal);
        Assert.Equal(255, MailSmtp.NewMessageId(new string('a', 220)).Length);
        Assert.EndsWith("@localhost>", MailSmtp.NewMessageId(new string('a', 221)), StringComparison.Ordinal);
    }

    /// <summary>
    /// 期望值取自 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的 DATA（Go output/go/mail-smtp-probe 的 long_headers、ascii_subject）。中文主题的编码字
    /// 切分与 Java 不同（Java 按二分切分），只比较解码结果与行宽。
    /// </summary>
    [Fact]
    public void HeaderFoldingMatchesJavaMail()
    {
        var to = Enumerable.Range(0, 6).Select(i => $"receiver-number-{i}@mail.example.org").ToList();
        Assert.Equal("receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n"
                     + "\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,\r\n"
                     + "\treceiver-number-4@mail.example.org,\r\n\treceiver-number-5@mail.example.org",
            MailMessages.AddressList("To: ".Length, to));
        Assert.Equal("cc-a@example.org, cc-receiver-with-long-name@sub.example.org",
            MailMessages.AddressList("Cc: ".Length, ["cc-a@example.org", "cc-receiver-with-long-name@sub.example.org"]));
        Assert.Equal("=?UTF-8?B?6IqL6YGT6YCa55+l5Lit5b+D?= <sender@example.com>",
            MailMessages.AddressList("From: ".Length, [MailMessages.AddressText("芋道通知中心", "sender@example.com")]));
        Assert.Equal("A very long plain ASCII subject line that goes on and on to exceed\r\n seventy six characters for folding",
            MailMessages.SubjectHeader("A very long plain ASCII subject line that goes on and on to exceed seventy six characters for folding"));
        Assert.Equal("\"a \\\"b\\\", c\" <x@example.com>", MailMessages.AddressText("a \"b\", c", "x@example.com"));

        const string subject = "这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！还有更多的中文内容继续延长主题长度";
        var header = MailMessages.SubjectHeader(subject);
        var lines = ("Subject: " + header).Split("\r\n");
        Assert.True(lines.Length >= 3, header);
        for (var i = 0; i < lines.Length; i++)
        {
            Assert.True(lines[i].Length <= 76 && (i == 0 || lines[i].StartsWith(' ')), $"第 {i} 行 {lines[i]}");
        }
        Assert.Equal(subject, DecodeEncodedWords(header.Replace("\r\n", "", StringComparison.Ordinal)));
    }

    [Fact]
    public void BuildEncodesInjectedHeaders()
    {
        var envelope = MailSmtpTests.TestEnvelope() with { Subject = "a\r\nBcc: evil@example.com", FromName = "" };
        var text = Encoding.UTF8.GetString(MailMessages.Build(envelope, "<id@example.com>"));
        var head = text[..text.IndexOf("\r\n\r\n", StringComparison.Ordinal)];
        Assert.DoesNotContain("\r\nBcc:", head, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("\r\nFrom: from@example.com\r\n", head, StringComparison.Ordinal);
        Assert.Contains("Subject: =?UTF-8?B?", head, StringComparison.Ordinal);
        Assert.DoesNotContain("secret@", text, StringComparison.Ordinal);
    }

    /// <summary>按 RFC 2047 解码 <c>=?UTF-8?B?...?=</c>，相邻编码字之间的空白忽略。</summary>
    internal static string DecodeEncodedWords(string header)
    {
        var bytes = new List<byte>();
        var builder = new StringBuilder();
        var position = 0;
        var lastWasWord = false;
        foreach (Match match in Regex.Matches(header, @"=\?UTF-8\?B\?([A-Za-z0-9+/=]*)\?="))
        {
            var between = header[position..match.Index];
            if (!(lastWasWord && string.IsNullOrWhiteSpace(between)))
            {
                builder.Append(Encoding.UTF8.GetString([.. bytes]));
                bytes.Clear();
                builder.Append(between);
            }
            bytes.AddRange(Convert.FromBase64String(match.Groups[1].Value));
            position = match.Index + match.Length;
            lastWasWord = true;
        }
        builder.Append(Encoding.UTF8.GetString([.. bytes]));
        builder.Append(header[position..]);
        return builder.ToString();
    }

    [Fact]
    public void SendRequestKeepsNullMailMembers()
    {
        var request = (MailTemplateSendReqVO)JsonBody.Read(typeof(MailTemplateSendReqVO),
            """{"toMails":[null,"a@b.com"],"ccMails":[null],"templateCode":"t"}"""u8);
        Assert.Equal([null, "a@b.com"], request.ToMails!);
        Assert.Equal([null], request.CcMails!);
        Assert.Null(request.BccMails);
    }
}
