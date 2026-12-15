using System.Globalization;
using System.Net;
using System.Net.Security;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;

namespace Yudao.Module.System.Mail;

/// <summary>SMTP 发送的可替换项，默认即生产配置。</summary>
internal sealed class MailSmtpOptions
{
    /// <summary>
    /// 在系统信任库之外另行信任的根证书（测试用）。系统信任库始终有效：系统校验通过的证书照常接受；只有证书链不受系统信任时才改用这些根证书
    /// 重建链，主机名不匹配或没有证书时不放行。null 或为空时只用系统信任库。
    /// </summary>
    public X509Certificate2Collection? TrustedRoots { get; init; }

    /// <summary>EHLO 与 Message-ID 用的本机名，null 时取主机名（取不到或不合法时为 localhost）。</summary>
    public string? LocalName { get; init; }

    /// <summary>一条应答（含多行应答的全部续行）最多的行数，超出按应答无法解析并关闭连接。</summary>
    public int MaxReplyLines { get; init; } = 100;

    /// <summary>一条应答累计的字节数上限（含各行的换行），超出按应答无法解析并关闭连接。</summary>
    public int MaxReplyBytes { get; init; } = 64 * 1024;

    /// <summary>单步、整次与 QUIT 时限用的时钟（测试换成可控时钟）。</summary>
    public TimeProvider Time { get; init; } = TimeProvider.System;
}

/// <summary>发件账号（MailSendServiceImpl#buildMailAccount：总是开启认证）。</summary>
/// <param name="Ssl">隐式 TLS（mail.smtp.ssl.enable）。</param>
/// <param name="StartTls">服务端声明时升级（mail.smtp.starttls.enable，不强制）。</param>
/// <param name="TimeoutMillis">每一步的时限（毫秒），不大于 0 时 60 秒；管理端接口只收 0～65535（同 Java <c>@Max(65535)</c>）。</param>
internal sealed record MailSmtpAccount(string Host, int Port, string Username, string Password, bool Ssl, bool StartTls, int TimeoutMillis);

/// <summary>发送失败：只有本地阶段、归一化的原因与数值应答码，不含服务端回复原文与底层异常链。</summary>
internal sealed class MailSendException(string stage, string reason) : Exception("SMTP " + stage + reason);

/// <summary>
/// SMTP 投递（照 Go <c>system/mail/smtp.go</c>，Go 对照 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑）：连接（隐式 TLS 时握手）→ EHLO（失败时
/// HELO）→ 服务端声明时 STARTTLS → 服务端声明 AUTH 或 AUTH=LOGIN 时认证（LOGIN 优先、其次 PLAIN）→ MAIL、RCPT（收件、抄送、密送）、DATA →
/// QUIT（失败不影响结果）。每一步按账号 timeout 限时（截止时间在该步开始时定下，见 <see cref="Session.BeginStep"/>），整次发送不超过 10 分钟
/// （单步时限更大时取单步时限）；到时或取消时关闭连接。没有引入 SMTP 库：System.Net.Mail.SmtpClient 不支持隐式 TLS，也给不出这里要的分步时限与
/// 失败分类。
/// </summary>
internal static class MailSmtp
{
    /// <summary>账号 timeout 为 0 时每一步的时限（Java 不限制，服务端不响应时后台线程一直挂起）。</summary>
    private static readonly TimeSpan DefaultStepTimeout = TimeSpan.FromSeconds(60);

    /// <summary>
    /// 一次发送（连接到 DATA 结束）的总时限。账号 timeout 经管理端最大 65535 毫秒，总时限即 10 分钟；库里直接写入更大的值时取该值（同 Go
    /// <c>max(maxSendDuration, step)</c>），这时单独一步就能用满总时限。
    /// </summary>
    private static readonly TimeSpan MaxSendDuration = TimeSpan.FromMinutes(10);

    /// <summary>邮件已被接收后等 QUIT 应答的上限（不超过单步时限）。</summary>
    private static readonly TimeSpan QuitTimeout = TimeSpan.FromSeconds(5);

    /// <summary>邮件日志 send_message_id 列的宽度（varchar(255)）。</summary>
    private const int MessageIdLimit = 255;

    /// <summary>服务端单行应答的长度上限（RFC 5321 为 512，留余量），超出按应答无法解析。</summary>
    private const int MaxReplyLine = 4096;

    /// <summary>投递一封 HTML 邮件，返回 Message-ID；失败抛 <see cref="MailSendException"/>，cancellationToken 结束时以「发送已取消」失败。</summary>
    public static async Task<string> SendAsync(MailSmtpOptions options, MailSmtpAccount account, MailEnvelope envelope,
        CancellationToken cancellationToken)
    {
        var step = account.TimeoutMillis > 0 ? TimeSpan.FromMilliseconds(account.TimeoutMillis) : DefaultStepTimeout;
        var total = step > MaxSendDuration ? step : MaxSendDuration;
        using var overallTimer = new CancellationTokenSource(total, options.Time);
        using var overall = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, overallTimer.Token);
        var session = new Session(options, account, step, overall.Token);
        var stage = "连接";
        try
        {
            await session.ConnectAsync().ConfigureAwait(false);
            var auth = await session.HelloAndSecureAsync(s => stage = s).ConfigureAwait(false);
            if (auth is not null)
            {
                stage = "认证";
                await session.AuthenticateAsync(auth.Value).ConfigureAwait(false);
            }
            stage = "投递";
            var localName = LocalName(options);
            var messageId = NewMessageId(localName);
            var data = MailMessages.Build(envelope, messageId);
            await session.CommandAsync($"MAIL FROM:<{envelope.From}>", 250).ConfigureAwait(false);
            foreach (var rcpt in envelope.To.Concat(envelope.Cc).Concat(envelope.Bcc))
            {
                await session.CommandAsync($"RCPT TO:<{rcpt}>", 25).ConfigureAwait(false);
            }
            await session.CommandAsync("DATA", 354).ConfigureAwait(false);
            await session.WriteDataAsync(data).ConfigureAwait(false);
            await session.QuitQuietlyAsync(step < QuitTimeout ? step : QuitTimeout).ConfigureAwait(false);
            return messageId;
        }
        catch (Exception exception) when (exception is not MailSendException)
        {
            if (overall.IsCancellationRequested)
            {
                throw cancellationToken.IsCancellationRequested
                    ? new MailSendException(stage, "失败：发送已取消")
                    : new MailSendException(stage, $"超时（整体超过 {(long)total.TotalMilliseconds} 毫秒）");
            }
            throw Classify(stage, step, exception);
        }
        finally
        {
            session.Dispose();
        }
    }

    /// <summary>把底层异常归一成「阶段 + 原因」。</summary>
    private static MailSendException Classify(string stage, TimeSpan step, Exception exception)
    {
        switch (exception)
        {
            case StepTimeoutException:
                return new MailSendException(stage, $"超时（{(long)step.TotalMilliseconds} 毫秒）");
            case SmtpReplyException reply:
                var kind = (reply.Code / 100) switch
                {
                    4 => "服务器暂时拒绝",
                    5 => "服务器永久拒绝",
                    _ => "服务器应答异常",
                };
                return new MailSendException(stage, $"失败：{kind}，应答码 {reply.Code}");
            case SmtpAuthException auth:
                return new MailSendException(stage, "失败：" + auth.Message);
            case SmtpProtocolException:
                return new MailSendException(stage, "失败：服务器应答无法解析");
            case CertificateRejectedException:
                return new MailSendException(stage, "失败：服务器证书校验失败");
            case AuthenticationException:
                return new MailSendException(stage, "失败：TLS 握手失败");
            case ConnectionClosedException:
                return new MailSendException(stage, "失败：连接被服务器关闭");
        }
        var socket = exception as SocketException ?? exception.InnerException as SocketException;
        var reason = socket?.SocketErrorCode switch
        {
            SocketError.HostNotFound or SocketError.NoData or SocketError.TryAgain => "无法解析服务器地址",
            SocketError.ConnectionRefused => "服务器拒绝连接",
            SocketError.ConnectionReset or SocketError.ConnectionAborted or SocketError.Shutdown => "连接被服务器关闭",
            SocketError.TimedOut => null,
            not null when exception is ConnectFailedException => "无法连接服务器",
            _ => "网络错误",
        };
        return reason is null
            ? new MailSendException(stage, $"超时（{(long)step.TotalMilliseconds} 毫秒）")
            : new MailSendException(stage, "失败：" + reason);
    }

    internal static string LocalName(MailSmtpOptions options)
    {
        if (!string.IsNullOrEmpty(options.LocalName))
        {
            return options.LocalName;
        }
        try
        {
            var name = Dns.GetHostName();
            if (name.Length > 0 && name.AsSpan().IndexOfAny(" \r\n") < 0)
            {
                return name;
            }
        }
        catch (SocketException)
        {
            // 取不到主机名时用 localhost
        }
        return "localhost";
    }

    /// <summary>
    /// <c>&lt;随机串@本机名&gt;</c>：与 JavaMail UniqueValue#getUniqueMessageIDValue 一样取本机名（EHLO 用的同一个，Java 为
    /// <c>&lt;哈希.序号.毫秒@本机名&gt;</c>）。本机名含字母、数字、<c>-</c>、<c>.</c> 以外的字符或总长超过 send_message_id 列宽时用 localhost，避免
    /// 服务端已接收而写库失败。
    /// </summary>
    internal static string NewMessageId(string host)
    {
        var id = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        if (!IsMessageIdHost(host) || id.Length + host.Length + 3 > MessageIdLimit)
        {
            host = "localhost";
        }
        return "<" + id + "@" + host + ">";
    }

    private static bool IsMessageIdHost(string host) =>
        host.Length > 0 && host.All(c => c is (>= 'a' and <= 'z') or (>= 'A' and <= 'Z') or (>= '0' and <= '9') or '-' or '.');

    /// <summary>认证机制（SMTPTransport#authenticate 的 LOGIN、PLAIN；DIGEST-MD5、NTLM、XOAUTH2 不实现）。</summary>
    internal enum AuthMechanism
    {
        Login,
        Plain,
    }

    /// <summary>
    /// SMTPTransport#authenticate：按 LOGIN、PLAIN 的顺序取第一个服务端支持的机制。支持指 AUTH 扩展的参数里有它（不区分大小写）；LOGIN 另外
    /// 兼容只写成 <c>AUTH=LOGIN</c> 的旧服务端，但前提是也声明了 AUTH 扩展，只声明 <c>AUTH=LOGIN</c> 时认证失败、不再投递。与 JavaMail 一样，
    /// 明文连接上也会认证。
    /// </summary>
    internal static AuthMechanism PickAuth(bool hasAuth, string mechanisms, bool loginHack)
    {
        if (!hasAuth)
        {
            throw new SmtpAuthException("服务器没有声明 LOGIN 或 PLAIN 认证");
        }
        var offered = mechanisms.ToUpperInvariant().Split([' ', '\t'], StringSplitOptions.RemoveEmptyEntries);
        if (offered.Contains("LOGIN") || loginHack)
        {
            return AuthMechanism.Login;
        }
        if (offered.Contains("PLAIN"))
        {
            return AuthMechanism.Plain;
        }
        throw new SmtpAuthException("服务器没有声明 LOGIN 或 PLAIN 认证");
    }

    /// <summary>一次 SMTP 会话：逐行读应答，每次读写按所在步骤的截止时间与整体令牌取消，取消后关闭连接。</summary>
    private sealed class Session(MailSmtpOptions options, MailSmtpAccount account, TimeSpan step, CancellationToken overall) : IDisposable
    {
        private TcpClient? _client;
        private Stream? _stream;
        private readonly byte[] _buffer = new byte[4096];
        private int _start;
        private int _end;
        private Dictionary<string, string> _extensions = new(StringComparer.Ordinal);
        private bool _certificateRejected;
        private long _stepStarted;

        /// <summary>
        /// 开始一步：TCP 连接、TLS 握手、问候、一条命令（写出与它的整条应答，含多行续行；AUTH LOGIN 的用户名、密码与 DATA 命令各算一条）、
        /// 正文（写出与结束应答）各算一步。截止时间是开始时刻加单步时限，步内的每次底层读写只用剩下的时间，读到数据不重新计时（Java
        /// mail.smtp.timeout 是每次读取的 SO_TIMEOUT，读到数据即重新计时）。所以服务端把一条应答拆成多段慢慢发时，整条应答仍在单步时限内结束。
        /// Go 同样按步设连接 deadline，但按 net/smtp 的调用划分：认证的全部往返共用一步，DATA 命令到正文结束应答共用一步，见 dotnet/AGENTS.md
        /// 第 9 节「邮件」。
        /// </summary>
        public void BeginStep() => _stepStarted = options.Time.GetTimestamp();

        public async Task ConnectAsync()
        {
            _client = new TcpClient();
            BeginStep();
            try
            {
                await RunStepAsync(token => _client.ConnectAsync(account.Host, account.Port, token)).ConfigureAwait(false);
            }
            catch (SocketException exception)
            {
                throw new ConnectFailedException(exception);
            }
            _stream = _client.GetStream();
            if (account.Ssl)
            {
                await UpgradeTlsAsync().ConfigureAwait(false);
            }
            BeginStep();
            var greeting = await ReadReplyAsync().ConfigureAwait(false);
            if (greeting.Code != 220)
            {
                throw new SmtpReplyException(greeting.Code);
            }
        }

        /// <summary>EHLO（失败时 HELO）、按需 STARTTLS 后重新 EHLO；返回要用的认证机制，服务端没有声明认证时为 null。</summary>
        public async Task<AuthMechanism?> HelloAndSecureAsync(Action<string> setStage)
        {
            await HelloAsync().ConfigureAwait(false);
            if (!account.Ssl && account.StartTls && _extensions.ContainsKey("STARTTLS"))
            {
                setStage("STARTTLS ");
                await CommandAsync("STARTTLS", 220).ConfigureAwait(false);
                await UpgradeTlsAsync().ConfigureAwait(false);
                await HelloAsync().ConfigureAwait(false);
            }
            setStage("认证");
            // 扩展名按服务端原样的大写匹配（同 Go net/smtp，JavaMail 不区分大小写），见 dotnet/AGENTS.md「邮件的差异」
            var hasAuth = _extensions.TryGetValue("AUTH", out var mechanisms);
            var loginHack = _extensions.ContainsKey("AUTH=LOGIN");
            return hasAuth || loginHack ? PickAuth(hasAuth, mechanisms ?? "", loginHack) : null;
        }

        private async Task HelloAsync()
        {
            var localName = LocalName(options);
            var reply = await SendAsync("EHLO " + localName, keepLines: true).ConfigureAwait(false);
            _extensions = new Dictionary<string, string>(StringComparer.Ordinal);
            if (reply.Code == 250)
            {
                // 第一行是问候，之后每行「扩展名 参数」
                foreach (var line in reply.Lines.Skip(1))
                {
                    var space = line.IndexOf(' ', StringComparison.Ordinal);
                    _extensions[space < 0 ? line : line[..space]] = space < 0 ? "" : line[(space + 1)..];
                }
                return;
            }
            await CommandAsync("HELO " + localName, 250).ConfigureAwait(false);
        }

        public async Task AuthenticateAsync(AuthMechanism mechanism)
        {
            var first = mechanism == AuthMechanism.Plain
                ? "AUTH PLAIN " + Base64("\0" + account.Username + "\0" + account.Password)
                : "AUTH LOGIN";
            var reply = await SendAsync(first).ConfigureAwait(false);
            var loginStep = 0;
            while (true)
            {
                if (reply.Code == 235)
                {
                    return;
                }
                if (reply.Code != 334)
                {
                    throw new SmtpReplyException(reply.Code);
                }
                string answer;
                if (mechanism == AuthMechanism.Plain)
                {
                    // PLAIN 在首个命令里带上凭据；服务端再回 334 时终止认证（PlainAuthenticator#doAuth「PLAIN asked for more」）
                    await AbortAuthAsync().ConfigureAwait(false);
                    throw new SmtpAuthException("服务器对 PLAIN 认证要求继续应答");
                }
                loginStep++;
                switch (loginStep)
                {
                    case 1:
                        answer = account.Username;
                        break;
                    case 2:
                        answer = account.Password;
                        break;
                    default:
                        await AbortAuthAsync().ConfigureAwait(false);
                        throw new SmtpAuthException("LOGIN 认证的应答次数过多");
                }
                reply = await SendAsync(Base64(answer)).ConfigureAwait(false);
            }
        }

        /// <summary>取消认证（同 Go net/smtp：回 <c>*</c>），之后不再投递；失败不影响已有的结果。</summary>
        private async Task AbortAuthAsync()
        {
            try
            {
                await SendAsync("*").ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is IOException or SocketException or SmtpProtocolException or ConnectionClosedException
                                              or StepTimeoutException or OperationCanceledException)
            {
                // 已经失败，忽略取消时的错误
            }
        }

        private static string Base64(string text) => Convert.ToBase64String(Encoding.UTF8.GetBytes(text));

        /// <summary>发送命令并要求应答码：expected 为三位数时精确匹配，两位数时匹配前两位（RCPT 的 250、251）。</summary>
        public async Task<Reply> CommandAsync(string line, int expected)
        {
            var reply = await SendAsync(line).ConfigureAwait(false);
            var ok = expected >= 100 ? reply.Code == expected : reply.Code / 10 == expected;
            return ok ? reply : throw new SmtpReplyException(reply.Code);
        }

        private async Task<Reply> SendAsync(string line, bool keepLines = false)
        {
            if (line.AsSpan().IndexOfAny('\r', '\n') >= 0)
            {
                throw new SmtpProtocolException();
            }
            var bytes = Encoding.UTF8.GetBytes(line + "\r\n");
            BeginStep();
            await RunStepAsync(token => _stream!.WriteAsync(bytes, token).AsTask()).ConfigureAwait(false);
            return await ReadReplyAsync(keepLines, null).ConfigureAwait(false);
        }

        /// <summary>写出正文（行首的点加倍）与结束标记，要求 250。</summary>
        public async Task WriteDataAsync(byte[] data)
        {
            var output = new List<byte>(data.Length + 64);
            var lineStart = true;
            foreach (var b in data)
            {
                if (lineStart && b == (byte)'.')
                {
                    output.Add((byte)'.');
                }
                output.Add(b);
                lineStart = b == (byte)'\n';
            }
            output.AddRange(lineStart ? ".\r\n"u8 : "\r\n.\r\n"u8);
            var payload = output.ToArray();
            BeginStep();
            await RunStepAsync(token => _stream!.WriteAsync(payload, token).AsTask()).ConfigureAwait(false);
            var reply = await ReadReplyAsync().ConfigureAwait(false);
            if (reply.Code != 250)
            {
                throw new SmtpReplyException(reply.Code);
            }
        }

        /// <summary>邮件已被接收：QUIT 只短暂等待，失败不影响结果。</summary>
        public async Task QuitQuietlyAsync(TimeSpan timeout)
        {
            try
            {
                var bytes = "QUIT\r\n"u8.ToArray();
                using var quitTimer = new CancellationTokenSource(timeout, options.Time);
                using var quit = CancellationTokenSource.CreateLinkedTokenSource(overall, quitTimer.Token);
                await _stream!.WriteAsync(bytes, quit.Token).ConfigureAwait(false);
                await ReadReplyAsync(keepLines: false, quit.Token).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // QUIT 的失败不影响已投递的结果
            catch (Exception)
#pragma warning restore CA1031
            {
                // 忽略
            }
        }

        private async Task UpgradeTlsAsync()
        {
            var ssl = new SslStream(_stream!, leaveInnerStreamOpen: false, ValidateCertificate);
            _stream = ssl;
            _start = _end = 0;
            BeginStep();
            try
            {
                await RunStepAsync(token => ssl.AuthenticateAsClientAsync(new SslClientAuthenticationOptions
                {
                    TargetHost = account.Host,
                    EnabledSslProtocols = SslProtocols.Tls12 | SslProtocols.Tls13,
                }, token)).ConfigureAwait(false);
            }
            catch (AuthenticationException) when (_certificateRejected)
            {
                throw new CertificateRejectedException();
            }
        }

        /// <summary>
        /// 校验证书链与主机名，同固定 Java：Angus Mail 2.0.5 <c>SocketFetcher#configureSSLSocket</c> 的
        /// <c>mail.smtp.ssl.checkserveridentity</c> 默认 true（按 LDAPS 规则校验主机名，隐式 TLS 与 STARTTLS 都经它），yudao 的
        /// <c>MailSendServiceImpl</c> 没有覆盖。信任库用系统信任库（Java 为 JDK 默认信任库）。配置了测试根证书时系统信任仍然有效，
        /// 只在系统校验仅因证书链失败时再按这些根证书重建链（<see cref="MailSmtpOptions.TrustedRoots"/>），主机名不匹配总是拒绝。
        /// </summary>
        private bool ValidateCertificate(object sender, X509Certificate? certificate, X509Chain? chain, SslPolicyErrors errors)
        {
            var ok = errors == SslPolicyErrors.None;
            if (!ok && options.TrustedRoots is { Count: > 0 } roots && certificate is not null
                && (errors & (SslPolicyErrors.RemoteCertificateNotAvailable | SslPolicyErrors.RemoteCertificateNameMismatch)) == 0)
            {
                using var custom = new X509Chain();
                custom.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust;
                custom.ChainPolicy.CustomTrustStore.AddRange(roots);
                custom.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
                ok = custom.Build(new X509Certificate2(certificate));
            }
            _certificateRejected = !ok;
            return ok;
        }

        private Task<Reply> ReadReplyAsync() => ReadReplyAsync(keepLines: false, null);

        /// <summary>
        /// 读一条应答（多行时直到「码 + 空格」的一行），各行码必须一致。单行不超过 <see cref="MaxReplyLine"/>，整条应答的行数与累计字节数
        /// 不超过 <see cref="MailSmtpOptions.MaxReplyLines"/>、<see cref="MailSmtpOptions.MaxReplyBytes"/>，超出时不再读后续的行，按应答无法解析
        /// （调用方随后关闭连接，失败原因不含应答原文）。只有 EHLO（keepLines）保留各行文字，其它应答只留应答码。
        /// </summary>
        private async Task<Reply> ReadReplyAsync(bool keepLines, CancellationToken? token)
        {
            var lines = keepLines ? new List<string>() : null;
            var code = -1;
            var remaining = options.MaxReplyBytes;
            for (var count = 1; ; count++)
            {
                if (count > options.MaxReplyLines || remaining <= 0)
                {
                    throw new SmtpProtocolException();
                }
                var (line, consumed) = await ReadLineAsync(remaining, token).ConfigureAwait(false);
                remaining -= consumed;
                if (line.Length < 3 || !int.TryParse(line.AsSpan(0, 3), NumberStyles.None, CultureInfo.InvariantCulture, out var lineCode)
                    || (line.Length > 3 && line[3] is not (' ' or '-')) || (code >= 0 && lineCode != code))
                {
                    throw new SmtpProtocolException();
                }
                code = lineCode;
                lines?.Add(line.Length > 4 ? line[4..] : "");
                if (line.Length == 3 || line[3] == ' ')
                {
                    return new Reply(code, lines ?? []);
                }
            }
        }

        /// <summary>读一行（去掉行尾 CR），返回文字与连同换行消耗的字节数；超过单行上限或本条应答剩余的字节数（budget）时抛出。</summary>
        private async Task<(string Text, int Consumed)> ReadLineAsync(int budget, CancellationToken? token)
        {
            var line = new List<byte>();
            while (true)
            {
                if (_start == _end)
                {
                    _start = 0;
                    _end = token is { } quitToken
                        ? await _stream!.ReadAsync(_buffer, quitToken).ConfigureAwait(false)
                        : await RunStepAsync(stepToken => _stream!.ReadAsync(_buffer, stepToken).AsTask()).ConfigureAwait(false);
                    if (_end == 0)
                    {
                        throw new ConnectionClosedException();
                    }
                }
                var newline = Array.IndexOf(_buffer, (byte)'\n', _start, _end - _start);
                var stop = newline < 0 ? _end : newline;
                line.AddRange(_buffer.AsSpan(_start, stop - _start));
                // 连同还没读到的换行一起计入，尚未结束的行到达余量即失败，不等服务端写完
                if (line.Count > MaxReplyLine || line.Count + 1 > budget)
                {
                    throw new SmtpProtocolException();
                }
                if (newline >= 0)
                {
                    _start = newline + 1;
                    var text = Encoding.UTF8.GetString(CollectionsMarshal.AsSpan(line));
                    return (text.EndsWith('\r') ? text[..^1] : text, line.Count + 1);
                }
                _start = _end;
            }
        }

        /// <summary>
        /// 在当前步骤剩下的时间内执行一次底层读写（同时受整体令牌约束）；步骤已到截止时间或执行中到时抛 <see cref="StepTimeoutException"/>（随后
        /// 关闭连接）。
        /// </summary>
        private async Task<T> RunStepAsync<T>(Func<CancellationToken, Task<T>> operation)
        {
            var remaining = step - options.Time.GetElapsedTime(_stepStarted);
            if (remaining <= TimeSpan.Zero)
            {
                throw new StepTimeoutException();
            }
            using var deadline = new CancellationTokenSource(remaining, options.Time);
            using var stepSource = CancellationTokenSource.CreateLinkedTokenSource(overall, deadline.Token);
            try
            {
                return await operation(stepSource.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException) when (!overall.IsCancellationRequested)
            {
                throw new StepTimeoutException();
            }
        }

        private async Task RunStepAsync(Func<CancellationToken, Task> operation) =>
            await RunStepAsync(async token =>
            {
                await operation(token).ConfigureAwait(false);
                return true;
            }).ConfigureAwait(false);

        private async Task RunStepAsync(Func<CancellationToken, ValueTask> operation) =>
            await RunStepAsync(token => operation(token).AsTask()).ConfigureAwait(false);

        public void Dispose()
        {
            _stream?.Dispose();
            _client?.Dispose();
        }
    }

    internal sealed record Reply(int Code, IReadOnlyList<string> Lines);

    private sealed class SmtpReplyException(int code) : Exception("SMTP 应答码 " + code.ToString(CultureInfo.InvariantCulture))
    {
        public int Code { get; } = code;
    }

    private sealed class SmtpProtocolException() : Exception("SMTP 应答无法解析");

    private sealed class SmtpAuthException(string reason) : Exception(reason);

    private sealed class StepTimeoutException() : Exception("SMTP 单步超时");

    private sealed class ConnectionClosedException() : Exception("SMTP 连接被关闭");

    private sealed class CertificateRejectedException() : Exception("SMTP 服务器证书校验失败");

    private sealed class ConnectFailedException(SocketException inner) : Exception("SMTP 连接失败", inner);
}
