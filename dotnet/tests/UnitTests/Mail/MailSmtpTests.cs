using System.Collections.Concurrent;
using System.Net;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Mq;
using Yudao.Module.System.Mail;

namespace Yudao.UnitTests.Mail;

/// <summary>
/// SMTP 投递对进程内的最小服务端：认证机制的选择、STARTTLS 与隐式 TLS、证书校验、失败分类、单步超时、取消与 QUIT 收尾。用例转写自 Go
/// <c>system/mail/smtp_test.go</c>（期望的认证与失败行为按 Angus Mail 2.0.5 实跑，见 Go output/go/mail-smtp-probe）。
/// </summary>
public sealed class MailSmtpTests
{
    internal static MailEnvelope TestEnvelope() => new(
        "芋道 测试", "from@example.com", ["a@example.com", "b@example.com"], ["c@example.com"], ["secret@example.com"], "标题 <b>&",
        "<p>你好，" + string.Concat(Enumerable.Repeat("内容", 50)) + "</p>", new DateTimeOffset(2026, 12, 6, 10, 0, 0, TimeSpan.Zero));

    private static MailSmtpAccount Account(int port, int timeout = 2000, bool ssl = false, bool startTls = false) =>
        new("127.0.0.1", port, "u", "p@ss", ssl, startTls, timeout);

    private static Task<string> SendAsync(MailSmtpAccount account, MailSmtpOptions? options = null) =>
        SendWithTokenAsync(account, TestContext.Current.CancellationToken, options);

    /// <summary>默认用不推进的时钟：各种时限都不会到，结果不受机器繁忙影响。要测时限的用例自己推进。2 分钟只防止用例挂住。</summary>
    private static Task<string> SendWithTokenAsync(MailSmtpAccount account, CancellationToken token, MailSmtpOptions? options = null) =>
        MailSmtp.SendAsync(options ?? new MailSmtpOptions { LocalName = "test", Time = new ManualTime() }, account, TestEnvelope(), token)
            .WaitAsync(TimeSpan.FromMinutes(2), CancellationToken.None);

    [Fact]
    public async Task SendPlainWithLoginAuth()
    {
        await using var server = FakeSmtpServer.Start();
        var id = await SendAsync(Account(server.Port));
        Assert.Matches("^<[0-9a-f]{32}@test>$", id);
        var snapshot = server.Snapshot();
        Assert.Equal(("u", "p@ss", false), (snapshot.User, snapshot.Pass, snapshot.TlsUsed));
        Assert.Equal(["RCPT TO:<a@example.com>", "RCPT TO:<b@example.com>", "RCPT TO:<c@example.com>", "RCPT TO:<secret@example.com>"],
            snapshot.Commands.Where(c => c.StartsWith("RCPT TO:", StringComparison.Ordinal)));
        Assert.Equal("EHLO test", snapshot.Commands[0]);
        Assert.Contains("MAIL FROM:<from@example.com>", snapshot.Commands);
        Assert.Equal("QUIT", snapshot.Commands[^1]);

        var message = ParsedMessage.Parse(snapshot.Data);
        Assert.Equal("标题 <b>&", MailFormatTests.DecodeEncodedWords(message.Header("Subject")!));
        Assert.Equal("芋道 测试 <from@example.com>", MailFormatTests.DecodeEncodedWords(message.Header("From")!));
        Assert.Equal("a@example.com, b@example.com", message.Header("To"));
        Assert.Equal("c@example.com", message.Header("Cc"));
        Assert.Null(message.Header("Bcc"));
        Assert.Equal(id, message.Header("Message-ID"));
        Assert.Equal("Sun, 06 Dec 2026 10:00:00 +0000", message.Header("Date"));
        Assert.DoesNotContain("secret@", snapshot.Data, StringComparison.Ordinal);
        Assert.Equal("text/html; charset=UTF-8", message.PartContentType);
        Assert.Equal(TestEnvelope().Html, message.PartBody);
    }

    [Theory]
    [InlineData("AUTH PLAIN", "AUTH PLAIN", null)]
    [InlineData("AUTH=LOGIN|AUTH CRAM-MD5 LOGIN", "AUTH LOGIN", null)]
    [InlineData("SIZE 100", null, null)] // 没有 AUTH 扩展：不认证
    [InlineData("AUTH CRAM-MD5", null, "SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证")]
    // 同时声明 AUTH 时 AUTH=LOGIN 让 LOGIN 优先于 PLAIN；只声明 AUTH=LOGIN 时认证失败、不投递（Angus Mail 2.0.5 实跑）
    [InlineData("AUTH PLAIN|AUTH=LOGIN", "AUTH LOGIN", null)]
    [InlineData("AUTH=LOGIN", null, "SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证")]
    public async Task AuthMechanisms(string ehlo, string? wantAuth, string? wantError)
    {
        await using var server = FakeSmtpServer.Start(s => s.Ehlo = [.. ehlo.Split('|')]);
        var error = await Record.ExceptionAsync(() => SendAsync(Account(server.Port)));
        var commands = server.Snapshot().Commands;
        var auth = commands.Where(c => c.StartsWith("AUTH", StringComparison.Ordinal))
            .Select(c => string.Join(' ', c.Split(' ').Take(2))).LastOrDefault();
        Assert.Equal(wantAuth, auth);
        Assert.Equal(wantError, error?.Message);
        Assert.Equal(wantError is null, commands.Any(c => c.StartsWith("MAIL", StringComparison.Ordinal)));
    }

    /// <summary>PLAIN 收到额外的 334 时终止认证、不投递（Java PlainAuthenticator#doAuth 抛「PLAIN asked for more」）。</summary>
    [Fact]
    public async Task PlainChallengeAborts()
    {
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Ehlo = ["AUTH PLAIN"];
            s.PlainChallenge = true;
        });
        var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(server.Port)));
        Assert.Equal("SMTP 认证失败：服务器对 PLAIN 认证要求继续应答", error.Message);
        Assert.DoesNotContain(server.Snapshot().Commands, c => c.StartsWith("MAIL", StringComparison.Ordinal));
    }

    /// <summary>
    /// 取消时立即关闭连接；QUIT 不应答时按较短的时限收尾，结果仍是成功。服务端停住后不断开，时钟也不自己走，发送能结束即说明取消与 QUIT
    /// 时限生效。取消在服务端收到 DATA、停住之后发出（固定 100 毫秒后取消时，机器繁忙会落在认证阶段）。
    /// </summary>
    [Fact]
    public async Task CancelAndQuit()
    {
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        await using (var server = FakeSmtpServer.Start(s =>
        {
            s.Stall = "DATA";
            s.OnCommand = line =>
            {
                if (line.StartsWith("DATA", StringComparison.OrdinalIgnoreCase))
                {
                    cancel.CancelAfter(TimeSpan.FromMilliseconds(100));
                }
                return Task.CompletedTask;
            };
        }))
        {
            var error = await Assert.ThrowsAsync<MailSendException>(() => SendWithTokenAsync(Account(server.Port, 5000), cancel.Token));
            Assert.Equal("SMTP 投递失败：发送已取消", error.Message);
        }
        var clock = new ManualTime();
        await using (var quit = FakeSmtpServer.Start(s => StallAndAdvance(s, "QUIT", clock, 300)))
        {
            await SendAsync(Account(quit.Port, 300), new MailSmtpOptions { LocalName = "test", Time = clock });
        }
    }

    /// <summary>服务端收到以 <paramref name="stall"/> 开头的命令后停住，并把时钟推进 <paramref name="millis"/> 毫秒。</summary>
    private static void StallAndAdvance(FakeSmtpServer server, string stall, ManualTime clock, int millis)
    {
        server.Stall = stall;
        server.OnCommand = line =>
        {
            if (line.StartsWith(stall, StringComparison.OrdinalIgnoreCase))
            {
                clock.Advance(TimeSpan.FromMilliseconds(millis));
            }
            return Task.CompletedTask;
        };
    }

    /// <summary>默认的系统时钟会让单步时限到期：问候之前、之后都属于连接阶段，机器再慢也是同一结果。</summary>
    [Fact]
    public async Task SystemClockTimesOut()
    {
        await using var server = FakeSmtpServer.Start(s => s.Stall = "EHLO");
        var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(server.Port, 500), new MailSmtpOptions { LocalName = "test" }));
        Assert.Equal("SMTP 连接超时（500 毫秒）", error.Message);
    }

    [Fact]
    public async Task StartTlsAndImplicitTls()
    {
        using var certificate = SelfSigned(out var root);
        var options = new MailSmtpOptions { TrustedRoots = [root], LocalName = "test", Time = new ManualTime() };

        await using (var starttls = FakeSmtpServer.Start(s =>
                     {
                         s.Certificate = certificate;
                         s.Ehlo = ["STARTTLS", "AUTH PLAIN"];
                     }))
        {
            await SendAsync(Account(starttls.Port, 3000, startTls: true), options);
            var snapshot = starttls.Snapshot();
            Assert.Equal((true, "u"), (snapshot.TlsUsed, snapshot.User));
            // 升级后重新 EHLO
            Assert.Equal(2, snapshot.Commands.Count(c => c.StartsWith("EHLO", StringComparison.Ordinal)));
        }

        // 没开 starttlsEnable：服务端支持也不升级
        await using (var plain = FakeSmtpServer.Start(s =>
                     {
                         s.Certificate = certificate;
                         s.Ehlo = ["STARTTLS", "AUTH PLAIN"];
                     }))
        {
            await SendAsync(Account(plain.Port, 3000), options);
            Assert.False(plain.Snapshot().TlsUsed);
        }

        await using (var implicitTls = FakeSmtpServer.Start(s =>
                     {
                         s.Certificate = certificate;
                         s.Implicit = true;
                     }))
        {
            await SendAsync(Account(implicitTls.Port, 3000, ssl: true), options);
            Assert.True(implicitTls.Snapshot().TlsUsed);
        }

        // 不信任的证书：连接阶段失败
        await using (var untrusted = FakeSmtpServer.Start(s =>
                     {
                         s.Certificate = certificate;
                         s.Implicit = true;
                     }))
        {
            var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(untrusted.Port, 3000, ssl: true)));
            Assert.Equal("SMTP 连接失败：服务器证书校验失败", error.Message);
        }
    }

    /// <summary>
    /// 测试根证书只补充信任链，不放宽主机名校验（同固定 Java：Angus Mail 2.0.5 的 checkserveridentity 默认 true）。同一张本机受信的根证书：
    /// 签给 127.0.0.1 的证书在隐式 TLS 与 STARTTLS 两种正常配置下都投递成功（<see cref="StartTlsAndImplicitTls"/>）；只签给另一个域名的证书在两种
    /// 配置下都在握手时拒绝，不认证、不投递。
    /// </summary>
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task TrustedRootDoesNotBypassHostName(bool implicitTls)
    {
        using var trusted = SelfSigned(out var trustedRoot);
        using var mismatched = SelfSigned(out var mismatchedRoot, otherHost: "mail.example.com");
        var options = new MailSmtpOptions { TrustedRoots = [trustedRoot, mismatchedRoot], LocalName = "test", Time = new ManualTime() };
        foreach (var (certificate, ok) in new[] { (trusted, true), (mismatched, false) })
        {
            await using var server = FakeSmtpServer.Start(s =>
            {
                s.Certificate = certificate;
                s.Implicit = implicitTls;
                s.Ehlo = ["STARTTLS", "AUTH PLAIN"];
            });
            var error = await Record.ExceptionAsync(() => SendAsync(Account(server.Port, 3000, ssl: implicitTls, startTls: !implicitTls), options));
            var snapshot = server.Snapshot();
            if (ok)
            {
                Assert.Null(error);
                Assert.Equal((true, "u"), (snapshot.TlsUsed, snapshot.User));
                continue;
            }
            var failure = Assert.IsType<MailSendException>(error);
            Assert.Equal(implicitTls ? "SMTP 连接失败：服务器证书校验失败" : "SMTP STARTTLS 失败：服务器证书校验失败", failure.Message);
            Assert.Null(snapshot.User);
            Assert.DoesNotContain(snapshot.Commands, c => c.StartsWith("MAIL", StringComparison.Ordinal));
        }
    }

    public static TheoryData<string, string> FailureCases => new()
    {
        { "AUTH=535 bad credentials", "SMTP 认证失败：服务器永久拒绝，应答码 535" },
        { "RCPT=550 no such user", "SMTP 投递失败：服务器永久拒绝，应答码 550" },
        { "MAIL=451 try later", "SMTP 投递失败：服务器暂时拒绝，应答码 451" },
        { "EHLO=hello|HELO=hello", "SMTP 连接失败：服务器应答无法解析" },
        { "EHLO=500 no|HELO=250 ok", "" }, // EHLO 被拒时改用 HELO，没有扩展即不认证
        { "stall=DATA", "SMTP 投递超时（500 毫秒）" },
        { "stall=EHLO", "SMTP 连接超时（500 毫秒）" },
    };

    [Theory]
    [MemberData(nameof(FailureCases))]
    public async Task Failures(string scenario, string want)
    {
        var clock = new ManualTime();
        await using var server = FakeSmtpServer.Start(s =>
        {
            foreach (var item in scenario.Split('|'))
            {
                var (key, value) = (item[..item.IndexOf('=', StringComparison.Ordinal)], item[(item.IndexOf('=', StringComparison.Ordinal) + 1)..]);
                if (key == "stall")
                {
                    StallAndAdvance(s, value, clock, 500);
                }
                else
                {
                    s.Reject[key] = value;
                }
            }
        });
        var error = await Record.ExceptionAsync(() => SendAsync(Account(server.Port, 500), new MailSmtpOptions { LocalName = "test", Time = clock }));
        Assert.Equal(want, error?.Message ?? "");
    }

    [Fact]
    public async Task ConnectionRefused()
    {
        var closed = new TcpListener(IPAddress.Loopback, 0);
        closed.Start();
        var port = ((IPEndPoint)closed.LocalEndpoint).Port;
        closed.Stop();
        var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(port, 500)));
        Assert.Equal("SMTP 连接失败：服务器拒绝连接", error.Message);
    }

    /// <summary>接口不限制端口范围：越界的端口记为发送失败，不漏出底层的参数异常（Java 同样记 FAILURE）。</summary>
    [Theory]
    [InlineData(-2)]
    [InlineData(65536)]
    [InlineData(70000)]
    public async Task PortOutOfRange(int port)
    {
        var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(port)));
        Assert.Equal("SMTP 连接失败：网络错误", error.Message);
    }

    [Fact]
    public async Task ServerClosesAfterGreeting()
    {
        await using var server = FakeSmtpServer.Start(s => s.CloseAfterGreeting = true);
        var error = await Assert.ThrowsAsync<MailSendException>(() => SendAsync(Account(server.Port, 500)));
        Assert.Equal("SMTP 连接失败：连接被服务器关闭", error.Message);
    }

    [Fact]
    public async Task LocalMailEventQueuesEachMessageOnceAndSupportsUnsubscribe()
    {
        using var queue = new MailSendQueue(NullLogger<MailSendQueue>.Instance);
        var delivered = new ConcurrentQueue<long>();
        var observed = new List<MailSendMessage>();
        var events = new LocalEvent<MailSendMessage>(message => queue.Run(message.LogId, _ =>
        {
            delivered.Enqueue(message.LogId);
            return Task.CompletedTask;
        }));
        var first = new MailSendMessage(7, 21, 42, null, "标题", "正文", ["to@example.com"], [], ["bcc@example.com"]);
        events.Published += observed.Add;
        events.Publish(first);
        events.Published -= observed.Add;
        events.Publish(first with { LogId = 22 });

        Assert.True(await queue.WaitAsync(TestContext.Current.CancellationToken));
        Assert.Equal([21L, 22L], delivered.Order());
        Assert.Same(first, Assert.Single(observed));
        Assert.Equal("MailSendMessage(LogId=21)", first.ToString());
    }

    /// <summary>停止服务时先等进行中的发送，时限到了取消它们（日志保持 INIT），后台异常不外抛。</summary>
    [Fact]
    public async Task SendQueueCancelsOnStop()
    {
        using var queue = new MailSendQueue(NullLogger<MailSendQueue>.Instance);
        var cancelled = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        queue.Run(1, async token =>
        {
            try
            {
                await Task.Delay(Timeout.Infinite, token);
            }
            catch (OperationCanceledException)
            {
                cancelled.SetResult(true);
            }
        });
        queue.Run(2, _ => throw new InvalidOperationException("后台异常"));
        using var stop = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));
        Assert.False(await queue.WaitAsync(stop.Token));
        Assert.True(await cancelled.Task.WaitAsync(TimeSpan.FromMinutes(1), TestContext.Current.CancellationToken));
        Assert.True(await queue.WaitAsync(CancellationToken.None));
    }

    /// <summary>停止或释放后封闭入队：迟到的发送不再执行（日志保持 INIT），释放后的派发也不抛异常。</summary>
    [Fact]
    public async Task SendQueueClosedAfterStop()
    {
        var ran = 0;
        using (var queue = new MailSendQueue(NullLogger<MailSendQueue>.Instance))
        {
            await queue.StopAsync(TestContext.Current.CancellationToken);
            queue.Run(1, _ =>
            {
                Interlocked.Increment(ref ran);
                return Task.CompletedTask;
            });
            Assert.True(await queue.WaitAsync(CancellationToken.None));
        }
        var disposed = new MailSendQueue(NullLogger<MailSendQueue>.Instance);
        disposed.Dispose();
        disposed.Run(2, _ =>
        {
            Interlocked.Increment(ref ran);
            return Task.CompletedTask;
        });
        await Task.Delay(50, TestContext.Current.CancellationToken);
        Assert.Equal(0, Volatile.Read(ref ran));
    }

    /// <summary>
    /// 正常的多行应答（问候、EHLO、MAIL）在小限额内照常投递；行数、累计字节恰好到达上限时通过，多 1 行或 1 字节即按应答无法解析失败，
    /// 失败原因不含服务端原文。
    /// </summary>
    [Theory]
    [InlineData(3, 4096, 3, 0, "")]
    [InlineData(3, 4096, 4, 0, "SMTP 投递失败：服务器应答无法解析")]
    [InlineData(100, 64, 2, 26, "")]
    [InlineData(100, 64, 2, 27, "SMTP 投递失败：服务器应答无法解析")]
    public async Task MultiLineReplyLimits(int maxLines, int maxBytes, int mailLines, int textLength, string want)
    {
        var text = new string('x', textLength);
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Greeting = ["220-fake", "220 ESMTP"];
            s.Reject["MAIL"] = string.Join('\n', Enumerable.Range(0, mailLines).Select(i => "250" + (i == mailLines - 1 ? " " : "-") + text));
        });
        var options = new MailSmtpOptions { LocalName = "test", MaxReplyLines = maxLines, MaxReplyBytes = maxBytes, Time = new ManualTime() };
        var error = await Record.ExceptionAsync(() => SendAsync(Account(server.Port), options));
        Assert.Equal(want, error?.Message ?? "");
        Assert.Equal(want.Length == 0, server.Snapshot().Commands.Contains("DATA"));
    }

    /// <summary>
    /// 服务端无休止地发续行：按默认上限（100 行、64 KiB）失败并关闭连接，不等超时（时钟不走，单步、整体与 QUIT 时限都不会到，能结束就是到了
    /// 上限）；短行先到行数上限，长行先到字节上限。问候阶段同样受限；QUIT 应答超限不影响已投递的结果。
    /// </summary>
    [Theory]
    [InlineData("MAIL", 60, "SMTP 投递失败：服务器应答无法解析")]
    [InlineData("MAIL", 4000, "SMTP 投递失败：服务器应答无法解析")]
    [InlineData("greeting", 60, "SMTP 连接失败：服务器应答无法解析")]
    [InlineData("EHLO", 4000, "SMTP 连接失败：服务器应答无法解析")]
    [InlineData("QUIT", 60, "")]
    public async Task EndlessContinuationFailsFast(string flood, int lineLength, string want)
    {
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Flood = flood;
            s.FloodLineLength = lineLength;
        });
        var error = await Record.ExceptionAsync(() => SendAsync(Account(server.Port, 10000)));
        Assert.Equal(want, error?.Message ?? "");
    }

    /// <summary>
    /// 单步的截止时间在该步开始时定下，步内读到数据不重新计时（可控时钟、本机正常 SMTP）。单步时限 1000 毫秒，MAIL 的应答分三行，服务端写每行之前
    /// 停住，用例推进 gap 后放行：间隔 300 时整条应答在 900 毫秒内到齐，照常投递并以 QUIT 收尾；间隔 600 时每段都短于单步时限，但第二段之后累计
    /// 1200 毫秒，按单步超时失败，不再 RCPT，也不发 QUIT（直接关闭连接）。Java mail.smtp.timeout 是每次读取的 SO_TIMEOUT，后一种情形在 Java 里能投递。
    /// 每次推进前取的是服务端停在第 i 行之前时、客户端等待中的计时器（比上一次取到的更新，<see cref="ManualTime.WaitForPendingTimerAsync"/>），
    /// 不按创建序号：被测代码每次底层读取各建一个计时器，EHLO 应答或 MAIL 的某一行被 TCP 分成几段读到时，后面的序号都会后移
    /// （c9279e7 按序号 7 + i 选，依赖问候、EHLO 与 MAIL 各行都一次读完）。取到的计时器都在 MAIL 这一步（时钟 0 开始）里，到期时刻都是 1000 毫秒，
    /// 推进之后新建的读取计时器也不是创建时刻加 1000 毫秒。
    /// </summary>
    [Theory]
    [InlineData(300, "", 3)]
    [InlineData(600, "SMTP 投递超时（1000 毫秒）", 2)]
    public async Task StepDeadlineDoesNotRestartOnRead(int gapMillis, string want, int reads)
    {
        var token = TestContext.Current.CancellationToken;
        var clock = new ManualTime();
        var stopped = System.Threading.Channels.Channel.CreateUnbounded<int>();
        using var lineGate = new SemaphoreSlim(0);
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Ehlo = [];
            s.Reject["MAIL"] = "250-a\n250-b\n250 c";
            s.BeforeReplyLine = async (_, line) =>
            {
                await stopped.Writer.WriteAsync(line, token);
                await lineGate.WaitAsync(token);
            };
        });
        var send = SendAsync(Account(server.Port, 1000), new MailSmtpOptions { LocalName = "test", Time = clock });
        var dues = new List<TimeSpan?>();
        // 计时器 1 是整体时限
        var last = 1;
        for (var i = 0; i < 3; i++)
        {
            var line = stopped.Reader.ReadAsync(token).AsTask();
            if (await Task.WhenAny(send, line) == send)
            {
                break;
            }
            Assert.Equal(i, await line);
            var pending = clock.WaitForPendingTimerAsync(last, token);
            if (await Task.WhenAny(send, pending) == send)
            {
                break;
            }
            (last, var due) = await pending;
            dues.Add(due);
            clock.Advance(TimeSpan.FromMilliseconds(gapMillis));
            lineGate.Release();
        }
        var error = await OutcomeAsync(send);
        // 失败时服务端还停在下一行之前，放行后它写给已关闭的连接并结束
        lineGate.Release(3);
        Assert.Equal(want, error?.Message ?? "");
        Assert.Equal(Enumerable.Repeat<TimeSpan?>(TimeSpan.FromMilliseconds(1000), reads), dues);
        var delivered = want.Length == 0;
        var commands = server.Snapshot().Commands;
        Assert.Equal(delivered, commands.Any(c => c.StartsWith("RCPT", StringComparison.Ordinal)));
        Assert.Equal(delivered, commands.Contains("QUIT"));
    }

    /// <summary>
    /// 账号 timeout 的取值（可控时钟）：问候迟迟不来时，0 按 60 秒、管理端上限 65535 按 65535 毫秒超时，差 1 毫秒照常投递并以 QUIT 收尾；库里直接
    /// 写入的 20 分钟大于 10 分钟总时限，总时限随之取 20 分钟，问候等了 700 秒仍照常投递。服务端在写问候之前停住，用例等到客户端的问候读取（计时器 1
    /// 整体时限、2 TCP 连接各只建一次，之后等待中的计时器；问候之前没有任何数据，不受 TCP 分段影响）再推进。超时后不发 QUIT。
    /// </summary>
    [Theory]
    [InlineData(0, 60_000, "SMTP 连接超时（60000 毫秒）")]
    [InlineData(65535, 65_535, "SMTP 连接超时（65535 毫秒）")]
    [InlineData(65535, 65_534, "")]
    [InlineData(1_200_000, 700_000, "")]
    public async Task AccountTimeoutBoundsGreeting(int timeoutMillis, int waitMillis, string want)
    {
        var token = TestContext.Current.CancellationToken;
        var clock = new ManualTime();
        using var gate = new SemaphoreSlim(0);
        var greeting = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Ehlo = [];
            s.OnCommand = async line =>
            {
                if (line == "(greeting)")
                {
                    greeting.TrySetResult();
                    await gate.WaitAsync(token);
                }
            };
        });
        var send = SendAsync(Account(server.Port, timeoutMillis), new MailSmtpOptions { LocalName = "test", Time = clock });
        var step = TimeSpan.FromMilliseconds(timeoutMillis > 0 ? timeoutMillis : 60_000);
        await greeting.Task.WaitAsync(token);
        var (_, due) = await clock.WaitForPendingTimerAsync(2, token);
        Assert.Equal(step, due);
        clock.Advance(TimeSpan.FromMilliseconds(waitMillis));
        gate.Release();
        var error = await OutcomeAsync(send);
        Assert.Equal(want, error?.Message ?? "");
        Assert.Equal(TimeSpan.FromMilliseconds(waitMillis), clock.Elapsed);
        Assert.Equal(want.Length == 0, server.Snapshot().Commands.Contains("QUIT"));
    }

    /// <summary>
    /// 整次发送的总时限（可控时钟）：timeout 为管理端上限 65535 毫秒时总时限是 10 分钟。服务端对问候与每条命令都等 60 秒才应答，每一步都在单步
    /// 时限内，第 10 步（第 7 个 RCPT）等到 600 秒时按整体超时失败，不再 DATA。Java 没有总时限。
    /// </summary>
    [Fact]
    public async Task OverallLimitWithMaximumAccountTimeout()
    {
        var token = TestContext.Current.CancellationToken;
        var clock = new ManualTime();
        var arrivals = System.Threading.Channels.Channel.CreateUnbounded<string>();
        using var gate = new SemaphoreSlim(0);
        await using var server = FakeSmtpServer.Start(s =>
        {
            s.Ehlo = [];
            s.OnCommand = async line =>
            {
                await arrivals.Writer.WriteAsync(line, token);
                await gate.WaitAsync(token);
            };
        });
        var recipients = Enumerable.Range(1, 10).Select(i => $"r{i}@example.com").ToList();
        var envelope = TestEnvelope() with { To = recipients, Cc = [], Bcc = [] };
        var send = MailSmtp.SendAsync(new MailSmtpOptions { LocalName = "test", Time = clock }, Account(server.Port, 65535), envelope, token);
        var waited = new List<string>();
        while (true)
        {
            var arrival = arrivals.Reader.ReadAsync(token).AsTask();
            if (await Task.WhenAny(send, arrival) == send)
            {
                break;
            }
            waited.Add(await arrival);
            clock.Advance(TimeSpan.FromSeconds(60));
            gate.Release();
        }
        var error = await OutcomeAsync(send);
        Assert.Equal("SMTP 投递超时（整体超过 600000 毫秒）", error?.Message);
        Assert.Equal(TimeSpan.FromMinutes(10), clock.Elapsed);
        Assert.Equal(10, waited.Count);
        Assert.Equal("RCPT TO:<r7@example.com>", waited[^1]);
        Assert.DoesNotContain("DATA", server.Snapshot().Commands);
    }

    /// <summary>等发送结束：成功为 null，失败为它的 <see cref="MailSendException"/>。</summary>
    private static async Task<MailSendException?> OutcomeAsync(Task<string> send)
    {
        try
        {
#pragma warning disable VSTHRD003 // 发送由调用方在本用例里启动，这里只等它结束
            await send;
#pragma warning restore VSTHRD003
            return null;
        }
        catch (MailSendException exception)
        {
            return exception;
        }
    }

    /// <summary>
    /// 签一张自签名证书（带私钥，供服务端用），root 为只含公钥的同一张证书。默认为 127.0.0.1 与 localhost 签发；
    /// <paramref name="otherHost"/> 不为 null 时只签给这个域名（连接 127.0.0.1 时主机名不匹配）。
    /// </summary>
    private static X509Certificate2 SelfSigned(out X509Certificate2 root, string? otherHost = null)
    {
        using var key = ECDsa.Create(ECCurve.NamedCurves.nistP256);
        var request = new CertificateRequest("CN=fake smtp", key, HashAlgorithmName.SHA256);
        var san = new SubjectAlternativeNameBuilder();
        if (otherHost is null)
        {
            san.AddDnsName("localhost");
            san.AddIpAddress(IPAddress.Loopback);
        }
        else
        {
            san.AddDnsName(otherHost);
        }
        request.CertificateExtensions.Add(san.Build());
        request.CertificateExtensions.Add(new X509BasicConstraintsExtension(true, false, 0, true));
        request.CertificateExtensions.Add(new X509KeyUsageExtension(X509KeyUsageFlags.DigitalSignature | X509KeyUsageFlags.KeyCertSign, true));
        request.CertificateExtensions.Add(new X509EnhancedKeyUsageExtension([new Oid("1.3.6.1.5.5.7.3.1")], false));
        using var created = request.CreateSelfSigned(DateTimeOffset.UtcNow.AddHours(-1), DateTimeOffset.UtcNow.AddHours(1));
        root = X509CertificateLoader.LoadCertificate(created.RawData);
        return X509CertificateLoader.LoadPkcs12(created.Export(X509ContentType.Pfx, "test"), "test");
    }

    /// <summary>解析投递的 DATA：邮件头（展开折行）与第一个 MIME 部分（base64 正文）。</summary>
    private sealed class ParsedMessage
    {
        private readonly Dictionary<string, string> _headers = new(StringComparer.OrdinalIgnoreCase);

        public string PartContentType { get; private set; } = "";

        public string PartBody { get; private set; } = "";

        public string? Header(string name) => _headers.GetValueOrDefault(name);

        public static ParsedMessage Parse(string data)
        {
            var result = new ParsedMessage();
            var split = data.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            foreach (var (name, value) in Headers(data[..split]))
            {
                result._headers[name] = value;
            }
            var contentType = result.Header("Content-Type")!;
            var boundary = contentType[(contentType.IndexOf("boundary=\"", StringComparison.Ordinal) + 10)..].TrimEnd('"');
            var body = data[(split + 4)..];
            var start = body.IndexOf("--" + boundary + "\r\n", StringComparison.Ordinal) + boundary.Length + 4;
            var end = body.IndexOf("\r\n--" + boundary, start, StringComparison.Ordinal);
            var part = body[start..end];
            var partSplit = part.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            var partHeaders = Headers(part[..partSplit]).ToDictionary(h => h.Name, h => h.Value, StringComparer.OrdinalIgnoreCase);
            result.PartContentType = partHeaders["Content-Type"];
            Assert.Equal("base64", partHeaders["Content-Transfer-Encoding"]);
            result.PartBody = Encoding.UTF8.GetString(Convert.FromBase64String(part[(partSplit + 4)..].Replace("\r\n", "", StringComparison.Ordinal)));
            return result;
        }

        private static IEnumerable<(string Name, string Value)> Headers(string block)
        {
            var unfolded = block.Replace("\r\n\t", "\t", StringComparison.Ordinal).Replace("\r\n ", " ", StringComparison.Ordinal);
            foreach (var line in unfolded.Split("\r\n"))
            {
                var colon = line.IndexOf(':', StringComparison.Ordinal);
                yield return (line[..colon], line[(colon + 1)..].Trim().Replace("\t", " ", StringComparison.Ordinal));
            }
        }
    }

    internal sealed record ServerSnapshot(IReadOnlyList<string> Commands, string Data, string? User, string? Pass, bool TlsUsed);

    /// <summary>进程内的最小 SMTP 服务端，按场景应答并记录收到的命令与邮件。</summary>
    private sealed class FakeSmtpServer : IAsyncDisposable
    {
        private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
        private readonly CancellationTokenSource _stop = new();
        private readonly Lock _lock = new();
        private readonly List<string> _commands = [];
        private readonly List<Task> _connections = [];
        private Task _accept = Task.CompletedTask;
        private string _data = "";
        private string? _user;
        private string? _pass;
        private bool _tlsUsed;

        public X509Certificate2? Certificate { get; set; }

        /// <summary>隐式 TLS。</summary>
        public bool Implicit { get; set; }

        /// <summary>EHLO 的扩展行。</summary>
        public List<string> Ehlo { get; set; } = ["AUTH LOGIN PLAIN"];

        /// <summary>命令动词 → 应答（如 RCPT → 550 no such user），多行应答用 <c>\n</c> 分隔。</summary>
        public Dictionary<string, string> Reject { get; } = new(StringComparer.Ordinal);

        /// <summary>问候的各行。</summary>
        public List<string> Greeting { get; set; } = ["220 fake ESMTP"];

        /// <summary>在问候（greeting）或收到该动词后不停地发续行，直到客户端断开。</summary>
        public string? Flood { get; set; }

        /// <summary>续行中应答码之后的文字长度。</summary>
        public int FloodLineLength { get; set; } = 60;

        /// <summary>收到以它开头的命令后不应答，也不断开，直到服务端释放（模拟超时）。</summary>
        public string? Stall { get; set; }

        /// <summary>对 AUTH PLAIN 再回 334，之后的应答一律 535。</summary>
        public bool PlainChallenge { get; set; }

        public bool CloseAfterGreeting { get; set; }

        /// <summary>写问候前（参数为 <c>(greeting)</c>）与收到每条命令后、应答之前等待它完成，用例借此在服务端应答前推进时钟。</summary>
        public Func<string, Task>? OnCommand { get; set; }

        /// <summary><see cref="Reject"/> 里多行应答的每一行写出前等待它完成（参数为动词与行号），用来把一条应答分段发出。</summary>
        public Func<string, int, Task>? BeforeReplyLine { get; set; }

        public int Port => ((IPEndPoint)_listener.LocalEndpoint).Port;

        public static FakeSmtpServer Start(Action<FakeSmtpServer>? configure = null)
        {
            var server = new FakeSmtpServer();
            configure?.Invoke(server);
            server._listener.Start();
            server._accept = server.AcceptAsync();
            return server;
        }

        public ServerSnapshot Snapshot()
        {
            lock (_lock)
            {
                return new ServerSnapshot([.. _commands], _data, _user, _pass, _tlsUsed);
            }
        }

        private async Task AcceptAsync()
        {
            while (!_stop.IsCancellationRequested)
            {
                TcpClient client;
                try
                {
                    client = await _listener.AcceptTcpClientAsync(_stop.Token);
                }
                catch (Exception e) when (e is OperationCanceledException or SocketException or ObjectDisposedException)
                {
                    return;
                }
                lock (_lock)
                {
                    _connections.Add(HandleAsync(client));
                }
            }
        }

        private async Task HandleAsync(TcpClient client)
        {
            using var _ = client;
            try
            {
                await ServeAsync(client.GetStream());
            }
            catch (Exception e) when (e is IOException or SocketException or OperationCanceledException or ObjectDisposedException
                                          or System.Security.Authentication.AuthenticationException)
            {
                // 客户端断开或握手失败
            }
        }

        private async Task ServeAsync(Stream stream)
        {
            var token = _stop.Token;
            if (Implicit)
            {
                stream = await UpgradeAsync(stream, token);
            }
            var reader = new StreamReader(stream, Encoding.UTF8, false, 1024, leaveOpen: true);
            async Task WriteAsync(string line) => await stream.WriteAsync(Encoding.UTF8.GetBytes(line + "\r\n"), token);
            async Task FloodAsync(string code)
            {
                var continuation = Encoding.UTF8.GetBytes(code + "-" + new string('x', FloodLineLength) + "\r\n");
                while (true)
                {
                    await stream.WriteAsync(continuation, token);
                }
            }
            if (Flood == "greeting")
            {
                await FloodAsync("220");
            }
            if (OnCommand is not null)
            {
                await OnCommand("(greeting)");
            }
            foreach (var greeting in Greeting)
            {
                await WriteAsync(greeting);
            }
            if (CloseAfterGreeting)
            {
                return;
            }
            while (await reader.ReadLineAsync(token) is { } line)
            {
                Record(line);
                var verb = line.Split(' ', 2)[0].ToUpperInvariant();
                if (OnCommand is not null)
                {
                    await OnCommand(line);
                }
                if (Stall is not null && line.StartsWith(Stall, StringComparison.OrdinalIgnoreCase))
                {
                    await Task.Delay(Timeout.Infinite, token);
                    return;
                }
                if (Flood == verb)
                {
                    await FloodAsync(verb switch
                    {
                        "QUIT" => "221",
                        _ => "250",
                    });
                }
                if (Reject.TryGetValue(verb, out var reply))
                {
                    var replyLines = reply.Split('\n');
                    for (var i = 0; i < replyLines.Length; i++)
                    {
                        if (BeforeReplyLine is not null)
                        {
                            await BeforeReplyLine(verb, i);
                        }
                        await WriteAsync(replyLines[i]);
                    }
                    continue;
                }
                switch (verb)
                {
                    case "EHLO":
                        var lines = new List<string> { "fake" };
                        lines.AddRange(Ehlo);
                        for (var i = 0; i < lines.Count; i++)
                        {
                            await WriteAsync("250" + (i == lines.Count - 1 ? " " : "-") + lines[i]);
                        }
                        break;
                    case "HELO":
                        await WriteAsync("250 fake");
                        break;
                    case "STARTTLS":
                        await WriteAsync("220 ready");
                        stream = await UpgradeAsync(stream, token);
                        reader = new StreamReader(stream, Encoding.UTF8, false, 1024, leaveOpen: true);
                        Ehlo = [.. Ehlo.Where(e => e != "STARTTLS")];
                        break;
                    case "AUTH":
                        var fields = line.Split(' ');
                        if (fields[1].Equals("PLAIN", StringComparison.OrdinalIgnoreCase))
                        {
                            if (PlainChallenge)
                            {
                                await WriteAsync("334 bW9yZQ==");
                                if (await reader.ReadLineAsync(token) is { } more)
                                {
                                    Record(more);
                                }
                                await WriteAsync("535 rejected");
                                continue;
                            }
                            var parts = Encoding.UTF8.GetString(Convert.FromBase64String(fields[2])).Split('\0');
                            SetAuth(parts[1], parts[2]);
                        }
                        else
                        {
                            await WriteAsync("334 VXNlcm5hbWU6");
                            var user = await reader.ReadLineAsync(token) ?? "";
                            await WriteAsync("334 UGFzc3dvcmQ6");
                            var pass = await reader.ReadLineAsync(token) ?? "";
                            SetAuth(Encoding.UTF8.GetString(Convert.FromBase64String(user)), Encoding.UTF8.GetString(Convert.FromBase64String(pass)));
                        }
                        await WriteAsync("235 ok");
                        break;
                    case "MAIL" or "RCPT" or "RSET" or "NOOP":
                        await WriteAsync("250 ok");
                        break;
                    case "DATA":
                        await WriteAsync("354 go");
                        var builder = new StringBuilder();
                        while (await reader.ReadLineAsync(token) is { } dataLine && dataLine != ".")
                        {
                            builder.Append(dataLine).Append("\r\n");
                        }
                        lock (_lock)
                        {
                            _data = builder.ToString();
                        }
                        await WriteAsync("250 queued");
                        break;
                    case "QUIT":
                        await WriteAsync("221 bye");
                        return;
                    default:
                        await WriteAsync("502 unknown");
                        break;
                }
            }
        }

        private async Task<Stream> UpgradeAsync(Stream stream, CancellationToken token)
        {
            var ssl = new SslStream(stream, leaveInnerStreamOpen: true);
            await ssl.AuthenticateAsServerAsync(new SslServerAuthenticationOptions { ServerCertificate = Certificate }, token);
            lock (_lock)
            {
                _tlsUsed = true;
            }
            return ssl;
        }

        private void Record(string line)
        {
            lock (_lock)
            {
                _commands.Add(line);
            }
        }

        private void SetAuth(string user, string pass)
        {
            lock (_lock)
            {
                (_user, _pass) = (user, pass);
            }
        }

        public async ValueTask DisposeAsync()
        {
            await _stop.CancelAsync();
            _listener.Stop();
#pragma warning disable VSTHRD003 // 接收循环由本对象启动，这里只等它退出
            await _accept;
#pragma warning restore VSTHRD003
            Task[] connections;
            lock (_lock)
            {
                connections = [.. _connections];
            }
            await Task.WhenAll(connections);
            _stop.Dispose();
        }
    }
}
