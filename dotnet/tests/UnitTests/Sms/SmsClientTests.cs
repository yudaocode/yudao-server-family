using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using Xunit;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Sms;

namespace Yudao.UnitTests.Sms;

/// <summary>
/// 五个短信渠道客户端（用例转写自 Go <c>system/sms/client_test.go</c>）：请求的地址、头、请求体与签名对照 Java 实测输出
/// （output/probes/sms/vectors.txt，SmsSignProbe 按各客户端源码逐行转写后在 JDK 17 上运行），响应与回调的各分支，传输失败的固定文案。
/// 渠道地址经 RewriteUrl 改到本机回环上的假渠道服务，Host 头仍是渠道的域名。
/// </summary>
public sealed class SmsClientTests
{
    /// <summary>阿里云、华为云、七牛云的时间为 2026-12-05T04:05:06Z，腾讯云与钉钉为 2025-12-05T04:05:06Z（毫秒 1764907506000）。</summary>
    private const string JavaVectors = """
        ALIYUN_QUERY=OutId=1024&PhoneNumbers=15601691300&SignName=%E8%8A%8B%E9%81%93%E6%BA%90%E7%A0%81&TemplateCode=SMS_207945135&TemplateParam=%7B%22code%22%3A9527%2C%22name%22%3A%22%E8%8A%8B%20%E9%81%93%2A~%22%7D
        ALIYUN_AUTH=ACS3-HMAC-SHA256 Credential=LTAIkey, SignedHeaders=host;x-acs-action;x-acs-content-sha256;x-acs-date;x-acs-signature-nonce;x-acs-version, Signature=9c2ad970ff680809f2670eac5ad4d997eb21eca66964f2ec303cb3c1aaba6251
        TENCENT_BODY={"PhoneNumberSet":["15601691300"],"SignName":"芋道源码","SmsSdkAppId":"1400000001","TemplateId":"1234567","TemplateParamSet":["9527","芋 道"]}
        TENCENT_AUTH=TC3-HMAC-SHA256 Credential=AKIDsecretId/2025-12-05/sms/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=1d2d30911da5ad4013ce3d455fdd2dbfddaedbf1d56253a170157a9fa163580d
        TENCENT_TEMPLATE_BODY={"International":0,"TemplateIdSet":[1234567]}
        HUAWEI_BODY=from=8824000001&to=15601691300&templateId=tpl+id&templateParas=%5B%229527%22%2C%22%E8%8A%8B+%E9%81%93%22%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=1024
        HUAWEI_AUTH=SDK-HMAC-SHA256 Access=hwAppKey, SignedHeaders=content-type;host;x-sdk-date, Signature=0cd72680354351f6c1006cc83d5144c190bf7a89e86d69dd2aa78db6ca6ca112
        QINIU_BODY={"template_id":"tpl-1","mobile":"15601691300","parameters":{"code":9527,"name":"芋 道"},"seq":"1024"}
        QINIU_AUTH=Qiniu qnAccess:alYPgdF97vugJbHqxmfOKbL-xZQ
        QINIU_GET_AUTH=Qiniu qnAccess:Gdk0qEf3sBXb-39-rEnUD_HxL-I
        DINGTALK_SIGN=rnI53A1TVzN+hVwpm7w9KhCQ3iP0DbTrq+FOlYYDsdI=
        DINGTALK_CONTENT=【模拟短信】\n手机号：15601691300\n短信日志编号：1024\n模板参数：{code=9527, name=芋 道}
        """;

    private static readonly TimeZoneInfo Shanghai = TimeZoneInfo.FindSystemTimeZoneById("Asia/Shanghai");
    private static readonly DateTimeOffset AliyunTime = new(2026, 12, 5, 4, 5, 6, TimeSpan.Zero);
    private static readonly DateTimeOffset TencentTime = new(2025, 12, 5, 4, 5, 6, TimeSpan.Zero);
    private const string FixedNonce = "0f8fad5b-d9cb-469f-a165-70867728950e";
    private const string FixedSerialNo = "11111111-2222-4333-8444-555555555555";
    private const string SecretMarker = "SECRET_TOKEN_123";
    private const string NotJsonText = "响应不是合法的 JSON";

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static string Vector(string name) =>
        JavaVectors.Split('\n').Select(line => line.Split('=', 2)).First(parts => parts[0] == name)[1];

    // ---------- 假渠道服务 ----------

    private sealed record Captured(string Method, string Host, string Path, string RawQuery, string Body, Dictionary<string, string> Headers)
    {
        public string Header(string name) => Headers.TryGetValue(name, out var value) ? value : "";
    }

    /// <summary>本机回环上的最小 HTTP/1.1 服务：每个连接读一个请求（按 Content-Length 读请求体），由 Handler 写响应后关闭。</summary>
    private sealed class FakeChannel : IAsyncDisposable
    {
        private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
        private readonly CancellationTokenSource _stop = new();
        private readonly Task _loop;

        public FakeChannel(Func<Captured, NetworkStream, CancellationToken, Task>? handler = null)
        {
            Handler = handler ?? Respond(200, "{}");
            _listener.Start();
            _loop = Task.Run(AcceptLoopAsync);
        }

        public Func<Captured, NetworkStream, CancellationToken, Task> Handler { get; set; }

        public ConcurrentQueue<Captured> Requests { get; } = new();

        public int Port => ((IPEndPoint)_listener.LocalEndpoint).Port;

        public Captured Last => Requests.Last();

        /// <summary>改写渠道地址：路径与查询串保持不变。</summary>
        public string Rewrite(string raw)
        {
            var rest = raw[(raw.IndexOf("://", StringComparison.Ordinal) + 3)..];
            var at = rest.IndexOfAny(['/', '?']);
            return "http://127.0.0.1:" + Port.ToString(CultureInfo.InvariantCulture) + (at >= 0 ? rest[at..] : "");
        }

        public SmsClientOptions Options(DateTimeOffset now, string uuid = FixedNonce, TimeSpan? timeout = null) =>
            new(Shanghai, Timeout: timeout, Now: () => now, Uuid: () => uuid, RewriteUrl: Rewrite);

        private async Task AcceptLoopAsync()
        {
            while (!_stop.IsCancellationRequested)
            {
                TcpClient connection;
                try
                {
                    connection = await _listener.AcceptTcpClientAsync(_stop.Token);
                }
                catch (Exception exception) when (exception is OperationCanceledException or SocketException or ObjectDisposedException)
                {
                    return;
                }
                _ = Task.Run(() => ServeAsync(connection));
            }
        }

        private async Task ServeAsync(TcpClient connection)
        {
            using (connection)
            {
                try
                {
                    var stream = connection.GetStream();
                    var data = new List<byte>();
                    var buffer = new byte[8192];
                    int headerEnd;
                    while ((headerEnd = IndexOf(data, "\r\n\r\n"u8.ToArray())) < 0)
                    {
                        var read = await stream.ReadAsync(buffer, _stop.Token);
                        if (read == 0)
                        {
                            return;
                        }
                        data.AddRange(buffer.AsSpan(0, read).ToArray());
                    }
                    var head = Encoding.UTF8.GetString(data.GetRange(0, headerEnd).ToArray()).Split("\r\n");
                    var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var line in head.Skip(1))
                    {
                        var colon = line.IndexOf(':', StringComparison.Ordinal);
                        headers[line[..colon]] = line[(colon + 1)..].Trim();
                    }
                    var length = headers.TryGetValue("Content-Length", out var text) ? int.Parse(text, CultureInfo.InvariantCulture) : 0;
                    while (data.Count - headerEnd - 4 < length)
                    {
                        var read = await stream.ReadAsync(buffer, _stop.Token);
                        if (read == 0)
                        {
                            break;
                        }
                        data.AddRange(buffer.AsSpan(0, read).ToArray());
                    }
                    var body = Encoding.UTF8.GetString(data.GetRange(headerEnd + 4, data.Count - headerEnd - 4).ToArray());
                    var parts = head[0].Split(' ');
                    var target = parts[1];
                    var question = target.IndexOf('?', StringComparison.Ordinal);
                    var captured = new Captured(parts[0], headers.GetValueOrDefault("Host", ""), question < 0 ? target : target[..question],
                        question < 0 ? "" : target[(question + 1)..], body, headers);
                    Requests.Enqueue(captured);
                    await Handler(captured, stream, _stop.Token);
                }
                catch (Exception exception) when (exception is IOException or OperationCanceledException or SocketException or ObjectDisposedException)
                {
                    // 客户端提前断开、服务停止
                }
            }
        }

        private static int IndexOf(List<byte> data, byte[] pattern)
        {
            for (var i = 0; i + pattern.Length <= data.Count; i++)
            {
                var match = true;
                for (var j = 0; j < pattern.Length && match; j++)
                {
                    match = data[i + j] == pattern[j];
                }
                if (match)
                {
                    return i;
                }
            }
            return -1;
        }

        public async ValueTask DisposeAsync()
        {
            await _stop.CancelAsync();
            _listener.Stop();
#pragma warning disable VSTHRD003 // _loop 是本服务自己用 Task.Run 启动的接收循环
            await _loop;
#pragma warning restore VSTHRD003
            _stop.Dispose();
        }
    }

    private static Func<Captured, NetworkStream, CancellationToken, Task> Respond(int status, string body, string extraHeaders = "") =>
        async (_, stream, token) =>
        {
            var bytes = Encoding.UTF8.GetBytes(body);
            var head = $"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n{extraHeaders}Content-Length: {bytes.Length}\r\nConnection: close\r\n\r\n";
            await stream.WriteAsync(Encoding.ASCII.GetBytes(head), token);
            await stream.WriteAsync(bytes, token);
        };

    private static List<SmsParam> Params(params string[] pairs)
    {
        var result = new List<SmsParam>();
        for (var i = 0; i + 1 < pairs.Length; i += 2)
        {
            result.Add(new SmsParam(pairs[i], JavaJsonValue.ParseFirst(pairs[i + 1])));
        }
        return result;
    }

    private static SmsChannelProperties AliyunProps(string? signature = "芋道源码") =>
        new(1, signature, SmsChannels.Aliyun, "LTAIkey", "aliSecret", null);

    private static SmsChannelProperties TencentProps(string? signature = "芋道源码") =>
        new(2, signature, SmsChannels.Tencent, "AKIDsecretId 1400000001", "tcSecret", null);

    private static SmsChannelProperties HuaweiProps(string? callbackUrl = "https://example.com/cb?a=1") =>
        new(3, "sign", SmsChannels.Huawei, "hwAppKey 8824000001", "hwSecret", callbackUrl);

    private static SmsChannelProperties QiniuProps() => new(4, null, SmsChannels.Qiniu, "qnAccess", "qnSecret", null);

    private static SmsChannelProperties DingTalkProps() => new(5, null, SmsChannels.DebugDingTalk, SecretMarker, "SECdingSecret", null);

    private static string Quote(string? value) => value is null ? "nil" : "\"" + value + "\"";

    private static string Describe(SmsSendResult r) =>
        string.Join(" ", r.Success ? "true" : "false", Quote(r.ApiCode), Quote(r.ApiMsg), Quote(r.ApiRequestId), Quote(r.SerialNo));

    private static string Describe(SmsTemplateResult? r) => r is null
        ? "<nil>"
        : string.Join(" ", Quote(r.Id), Quote(r.Content), r.AuditStatus?.ToString(CultureInfo.InvariantCulture) ?? "nil", Quote(r.AuditReason));

    private static string Describe(SmsReceiveResult r) => string.Join(" ",
        r.Success is null ? "nil" : r.Success.Value ? "true" : "false", Quote(r.ErrorCode), Quote(r.ErrorMsg), Quote(r.Mobile),
        r.ReceiveTime is { } time ? SmsJavaSemanticsTests.JavaLocalDateTime(time) + "@Asia/Shanghai" : "nil", Quote(r.SerialNo),
        r.LogId?.ToString(CultureInfo.InvariantCulture) ?? "nil");

    private static string ErrorClass(Exception exception) =>
        exception is JavaException java ? java.JavaClass + ": " + java.Message : "<" + exception.Message + ">";

    private static async Task WantErrorAsync(Func<Task> action, string want)
    {
        Exception? caught = null;
        try
        {
            await action();
        }
#pragma warning disable CA1031 // 测试里收集任意异常再比对
        catch (Exception exception)
#pragma warning restore CA1031
        {
            caught = exception;
        }
        Assert.NotNull(caught);
        Assert.True(ErrorClass(caught).StartsWith(want, StringComparison.Ordinal), $"错误 {ErrorClass(caught)}，期望以 {want} 开头");
    }

    private static void WantError(Action action, string want)
    {
        Exception? caught = null;
        try
        {
            action();
        }
#pragma warning disable CA1031 // 测试里收集任意异常再比对
        catch (Exception exception)
#pragma warning restore CA1031
        {
            caught = exception;
        }
        Assert.NotNull(caught);
        Assert.True(ErrorClass(caught).StartsWith(want, StringComparison.Ordinal), $"错误 {ErrorClass(caught)}，期望以 {want} 开头");
    }

    // ---------- 与 Java 签名向量逐字节比对 ----------

    [Fact]
    public async Task AliyunSendMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200, """{"Code":"OK","Message":"OK","BizId":"b1","RequestId":"r1"}"""));
        var client = SmsClients.Create(AliyunProps(), fake.Options(AliyunTime));
        var result = await client.SendSmsAsync(1024, "15601691300", "SMS_207945135", Params("code", "9527", "name", "\"芋 道*~\""), Ct);
        var got = fake.Last;
        Assert.Equal(Vector("ALIYUN_QUERY"), got.RawQuery);
        Assert.Equal(Vector("ALIYUN_AUTH"), got.Header("Authorization"));
        Assert.Equal(("POST", "dysmsapi.aliyuncs.com", "/", ""), (got.Method, got.Host, got.Path, got.Body));
        Assert.Equal("SendSms", got.Header("x-acs-action"));
        Assert.Equal("2017-05-25", got.Header("x-acs-version"));
        Assert.Equal("2026-12-05T04:05:06Z", got.Header("x-acs-date"));
        Assert.Equal(FixedNonce, got.Header("x-acs-signature-nonce"));
        Assert.Equal("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", got.Header("x-acs-content-sha256"));
        Assert.Equal("application/x-www-form-urlencoded;charset=UTF-8", got.Header("Content-Type"));
        Assert.Equal("true \"OK\" \"OK\" \"r1\" \"b1\"", Describe(result));
    }

    [Fact]
    public async Task TencentSendMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200,
            """{"Response":{"SendStatusSet":[{"SerialNo":"s1","PhoneNumber":"+8615601691300","Fee":1,"Code":"Ok","Message":"send success"}],"RequestId":"r1"}}"""));
        var client = SmsClients.Create(TencentProps(), fake.Options(TencentTime));
        var result = await client.SendSmsAsync(1024, "15601691300", "1234567", Params("code", "9527", "name", "\"芋 道\""), Ct);
        var got = fake.Last;
        Assert.Equal(Vector("TENCENT_BODY"), got.Body);
        Assert.Equal(Vector("TENCENT_AUTH"), got.Header("Authorization"));
        Assert.Equal(("POST", "sms.tencentcloudapi.com", "/"), (got.Method, got.Host, got.Path));
        Assert.Equal("application/json; charset=utf-8", got.Header("Content-Type"));
        Assert.Equal("SendSms", got.Header("X-TC-Action"));
        Assert.Equal("1764907506", got.Header("X-TC-Timestamp"));
        Assert.Equal("2021-01-11", got.Header("X-TC-Version"));
        Assert.Equal("ap-guangzhou", got.Header("X-TC-Region"));
        Assert.Equal("true nil \"send success\" \"r1\" \"s1\"", Describe(result));
    }

    [Fact]
    public async Task TencentTemplateBodyMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200,
            """{"Response":{"DescribeTemplateStatusSet":[{"TemplateId":1234567,"TemplateContent":"验证码{1}","StatusCode":0,"ReviewReply":""}],"RequestId":"r"}}"""));
        var client = SmsClients.Create(TencentProps(), fake.Options(TencentTime));
        var result = await client.GetSmsTemplateAsync("1234567", Ct);
        Assert.Equal(Vector("TENCENT_TEMPLATE_BODY"), fake.Last.Body);
        Assert.Equal("DescribeSmsTemplateList", fake.Last.Header("X-TC-Action"));
        Assert.Equal("\"1234567\" \"验证码{1}\" 2 \"\"", Describe(result));
    }

    [Fact]
    public async Task HuaweiSendMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200,
            """{"code":"000000","description":"Success","result":[{"total":1,"originTo":"+8615601691300","createTime":"2026-12-05T04:05:06Z","from":"8824000001","smsMsgId":"m1","countryId":"CN","status":"000000"}]}"""));
        var client = SmsClients.Create(HuaweiProps(), fake.Options(AliyunTime));
        var result = await client.SendSmsAsync(1024, "15601691300", "tpl id", Params("code", "9527", "name", "\"芋 道\""), Ct);
        var got = fake.Last;
        Assert.Equal(Vector("HUAWEI_BODY"), got.Body);
        Assert.Equal(Vector("HUAWEI_AUTH"), got.Header("Authorization"));
        Assert.Equal(("POST", "smsapi.cn-north-4.myhuaweicloud.com:443", "/sms/batchSendSms/v1"), (got.Method, got.Host, got.Path));
        Assert.Equal("20261205T040506Z", got.Header("X-Sdk-Date"));
        Assert.Equal("application/x-www-form-urlencoded", got.Header("Content-Type"));
        Assert.Equal("true \"000000\" nil nil \"m1\"", Describe(result));
    }

    [Fact]
    public async Task QiniuMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200, """{"message_id":"m1"}"""));
        var client = SmsClients.Create(QiniuProps(), fake.Options(AliyunTime));
        var result = await client.SendSmsAsync(1024, "15601691300", "tpl-1", Params("code", "9527", "name", "\"芋 道\""), Ct);
        var got = fake.Last;
        Assert.Equal(Vector("QINIU_BODY"), got.Body);
        Assert.Equal(Vector("QINIU_AUTH"), got.Header("Authorization"));
        Assert.Equal(("POST", "sms.qiniuapi.com", "/v1/message/single"), (got.Method, got.Host, got.Path));
        Assert.Equal("20261205T040506Z", got.Header("X-Qiniu-Date"));
        Assert.Equal("application/json", got.Header("Content-Type"));
        Assert.Equal("true nil nil nil \"m1\"", Describe(result));

        // 模板查询：GET，签名里没有请求体
        fake.Handler = Respond(200, """{"id":"tpl-1","template":"验证码${code}","audit_status":"passed","reject_reason":""}""");
        var template = await client.GetSmsTemplateAsync("tpl-1", Ct);
        got = fake.Last;
        Assert.Equal(Vector("QINIU_GET_AUTH"), got.Header("Authorization"));
        Assert.Equal(("GET", "/v1/template/tpl-1", ""), (got.Method, got.Path, got.Body));
        Assert.Equal("\"tpl-1\" \"验证码${code}\" 2 \"\"", Describe(template));
    }

    [Fact]
    public async Task DingTalkMatchesJavaVector()
    {
        await using var fake = new FakeChannel(Respond(200, """{"errcode":0,"errmsg":"ok"}"""));
        var client = SmsClients.Create(DingTalkProps(), fake.Options(TencentTime, FixedSerialNo));
        var result = await client.SendSmsAsync(1024, "15601691300", "ignored", Params("code", "9527", "name", "\"芋 道\""), Ct);
        var got = fake.Last;
        // sign 不做 URL 编码，同 Java
        Assert.Equal("access_token=" + SecretMarker + "&timestamp=1764907506000&sign=" + Vector("DINGTALK_SIGN"), got.RawQuery);
        Assert.Equal(("POST", "oapi.dingtalk.com", "/robot/send"), (got.Method, got.Host, got.Path));
        var content = Vector("DINGTALK_CONTENT").Replace("\\n", "\n", StringComparison.Ordinal);
        // Java 的请求体是 HashMap，遍历顺序为 text 在前、msgtype 在后（HutoolProbe 的 HASHMAP_ORDER 实测）
        Assert.Equal("{\"text\":{\"content\":" + JavaJsonText.Quote(content) + "},\"msgtype\":\"text\"}", got.Body);
        Assert.Equal("application/json;charset=UTF-8", got.Header("Content-Type"));
        Assert.Equal("true \"0\" nil nil \"" + FixedSerialNo + "\"", Describe(result));
    }

    // ---------- 各渠道的响应与异常 ----------

    [Fact]
    public async Task AliyunSendAndTemplateBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(AliyunProps(), fake.Options(AliyunTime));

        // 响应不是 OK
        fake.Handler = Respond(400, """{"Code":"isv.BUSINESS_LIMIT_CONTROL","Message":"触发限流","RequestId":"r2"}""");
        var result = await client.SendSmsAsync(1, "1", "T", [], Ct);
        Assert.Equal("false \"isv.BUSINESS_LIMIT_CONTROL\" \"触发限流\" \"r2\" nil", Describe(result));
        Assert.Contains("TemplateParam=%7B%7D", fake.Last.RawQuery, StringComparison.Ordinal);

        // 重复的参数名：位置取第一次、值取最后一次
        fake.Handler = Respond(200, """{"Code":"OK"}""");
        await client.SendSmsAsync(1, "1", "T", Params("a", "1", "b", "2", "a", "3"), Ct);
        Assert.Contains("TemplateParam=" + SmsJava.PercentCode("{\"a\":3,\"b\":2}"), fake.Last.RawQuery, StringComparison.Ordinal);

        // 模板状态
        Task<SmsTemplateResult?> StatusAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.GetSmsTemplateAsync("SMS_1", Ct);
        }
        foreach (var (code, want) in new[] { ("0", "1"), ("1", "2"), ("2", "3"), ("\"1\"", "2") })
        {
            var template = await StatusAsync("""{"Code":"OK","TemplateCode":"SMS_1","TemplateContent":"内容","TemplateStatus":""" + code + ""","Reason":"原因"}""");
            Assert.Equal("\"SMS_1\" \"内容\" " + want + " \"原因\"", Describe(template));
        }
        Assert.Equal("TemplateCode=SMS_1", fake.Last.RawQuery);
        Assert.Equal("GetSmsTemplate", fake.Last.Header("x-acs-action"));
        Assert.Null(await StatusAsync("""{"Code":"isv.TEMPLATE_MISSING","Message":"x"}"""));
        await WantErrorAsync(() => StatusAsync("""{"Code":"OK","TemplateStatus":3}"""), "IllegalArgumentException: 未知审核状态(3)");
        await WantErrorAsync(() => StatusAsync("""{"Code":"OK"}"""), "NullPointerException");
        await WantErrorAsync(() => StatusAsync("""{"Code":"OK","TemplateStatus":null}"""), "NullPointerException");
        Assert.Equal("nil nil 2 nil", Describe(await StatusAsync("""{"Code":"OK","TemplateStatus":1,"Reason":null}""")));
    }

    [Fact]
    public async Task AliyunRequiresSignature()
    {
        await using var fake = new FakeChannel();
        foreach (var signature in new[] { null, "", "  \t" })
        {
            var client = SmsClients.Create(AliyunProps(signature), fake.Options(AliyunTime));
            await WantErrorAsync(() => client.SendSmsAsync(1, "1", "T", [], Ct), "IllegalArgumentException: 短信签名不能为空");
        }
        Assert.Empty(fake.Requests);
    }

    [Fact]
    public async Task TencentBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(TencentProps(), fake.Options(TencentTime));
        Task<SmsSendResult> SendAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.SendSmsAsync(1, "13800000000", "100", Params("k", "1.0"), Ct);
        }

        var result = await SendAsync("""{"Response":{"Error":{"Code":"AuthFailure.SignatureFailure","Message":"签名失败"},"RequestId":"r1"}}""");
        Assert.Equal("false \"AuthFailure.SignatureFailure\" \"签名失败\" \"r1\" nil", Describe(result));
        Assert.Contains("\"TemplateParamSet\":[\"1.0\"]", fake.Last.Body, StringComparison.Ordinal);
        result = await SendAsync("""{"Response":{"SendStatusSet":[{"Code":"LimitExceeded.PhoneNumberDailyLimit","Message":"超限","SerialNo":""}],"RequestId":"r1"}}""");
        Assert.Equal("false nil \"超限\" \"r1\" \"\"", Describe(result));
        foreach (var (body, error) in new[]
                 {
                     ("{}", "NullPointerException"),
                     ("""{"Response":null}""", "NullPointerException"),
                     ("""{"Response":{"RequestId":"r"}}""", "NullPointerException"),
                     ("""{"Response":{"SendStatusSet":[]}}""", "NullPointerException"),
                     ("""{"Response":{"SendStatusSet":"abc"}}""", "JSONException"),
                     ("""{"Response":[1]}""", "ClassCastException"),
                 })
        {
            await WantErrorAsync(() => SendAsync(body), error);
        }
        // SendStatusSet 里是数字：Hutool 当成空对象，各字段都是 null
        Assert.Equal("false nil nil nil nil", Describe(await SendAsync("""{"Response":{"SendStatusSet":[1]}}""")));

        // 没有 SignName 时 Hutool 不写该键
        var noSign = SmsClients.Create(TencentProps(null), fake.Options(TencentTime));
        fake.Handler = Respond(200, """{"Response":{"SendStatusSet":[{"Code":"Ok"}]}}""");
        await noSign.SendSmsAsync(1, "1", "2", [], Ct);
        Assert.Equal("""{"PhoneNumberSet":["1"],"SmsSdkAppId":"1400000001","TemplateId":"2","TemplateParamSet":[]}""", fake.Last.Body);
    }

    [Fact]
    public async Task TencentTemplateBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(TencentProps(), fake.Options(TencentTime));
        Task<SmsTemplateResult?> GetAsync(string templateId, string response)
        {
            fake.Handler = Respond(200, response);
            return client.GetSmsTemplateAsync(templateId, Ct);
        }
        static string Set(string item) => """{"Response":{"DescribeTemplateStatusSet":[""" + item + """],"RequestId":"r"}}""";
        foreach (var (code, want) in new[] { ("1", "1"), ("0", "2"), ("-1", "3") })
        {
            var template = await GetAsync("007", Set("""{"TemplateContent":"内容","StatusCode":""" + code + ""","ReviewReply":"回复"}"""));
            Assert.Equal("\"007\" \"内容\" " + want + " \"回复\"", Describe(template));
        }
        Assert.Equal("""{"International":0,"TemplateIdSet":[7]}""", fake.Last.Body);
        await WantErrorAsync(() => GetAsync("1", Set("""{"TemplateContent":"c","StatusCode":2,"ReviewReply":"r"}""")), "IllegalArgumentException: 未知审核状态(2)");
        await WantErrorAsync(() => GetAsync("1", Set("""{"StatusCode":0,"ReviewReply":"r"}""")), "NullPointerException");
        await WantErrorAsync(() => GetAsync("1", Set("""{"TemplateContent":"c","ReviewReply":"r"}""")), "NullPointerException");
        await WantErrorAsync(() => GetAsync("1", Set("""{"TemplateContent":"c","StatusCode":0}""")), "NullPointerException");
        await WantErrorAsync(() => GetAsync("1", Set("")), "NullPointerException");
        await WantErrorAsync(() => GetAsync("1", """{"Response":{"Error":{"Code":"X","Message":"m"},"RequestId":"r"}}"""), "NullPointerException");
        // ReviewReply 为 JSON null 时 toString 是 "null"
        Assert.Equal("\"1\" \"c\" 2 \"null\"", Describe(await GetAsync("1", Set("""{"TemplateContent":"c","StatusCode":0,"ReviewReply":null}"""))));

        var before = fake.Requests.Count;
        foreach (var (input, message) in new[]
                 {
                     ("abc", "For input string: \"abc\""), ("", "For input string: \"\""), (" 1", "For input string: \" 1\""),
                     ("2147483648", "For input string: \"2147483648\""), ("1.5", "For input string: \"1.5\""),
                 })
        {
            await WantErrorAsync(() => client.GetSmsTemplateAsync(input, Ct), "NumberFormatException: " + message);
        }
        Assert.Equal(before, fake.Requests.Count);
    }

    [Fact]
    public async Task HuaweiBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(HuaweiProps(), fake.Options(AliyunTime));
        Task<SmsSendResult> SendAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.SendSmsAsync(9, "13800000000", "tpl", [], Ct);
        }
        // 密钥不正确：没有 result
        Assert.Equal("false \"E000510\" \"Unauthorized\" nil nil", Describe(await SendAsync("""{"code":"E000510","description":"Unauthorized"}""")));
        Assert.Equal("from=8824000001&to=13800000000&templateId=tpl&templateParas=%5B%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=9",
            fake.Last.Body);
        // code 不是 000000（APICode 取 result[0].status）
        Assert.Equal("false \"E200015\" nil nil \"m2\"",
            Describe(await SendAsync("""{"code":"E200015","description":"x","result":[{"smsMsgId":"m2","status":"E200015"}]}""")));
        foreach (var (body, error) in new[]
                 {
                     ("""{"code":"000000","result":[]}""", "NullPointerException"),
                     ("""{"code":"000000","result":null}""", "NullPointerException"),
                     ("""{"code":"000000","result":"abc"}""", "JSONException"),
                     ("""{"code":"000000","result":{"a":1}}""", "ClassCastException"),
                     ("""{"code":"000000","result":[[1]]}""", "ClassCastException"),
                     ("""{"code":"000000","result":["{"]}""", "JSONException"),
                     ("""{"code":"000000","result":[null,1]}""", "NullPointerException"),
                 })
        {
            await WantErrorAsync(() => SendAsync(body), error);
        }

        // 回调地址与手机号为空时整段不写（含前面的 &）
        var noCallback = SmsClients.Create(HuaweiProps(null), fake.Options(AliyunTime));
        fake.Handler = Respond(200, """{"code":"000000","result":[{"smsMsgId":"m"}]}""");
        await noCallback.SendSmsAsync(9, "", "tpl", [], Ct);
        Assert.Equal("from=8824000001&templateId=tpl&templateParas=%5B%5D&extend=9", fake.Last.Body);

        // 模板查询不联网：只校验「编号 sender」
        var before = fake.Requests.Count;
        Assert.Equal("\"tpl8823 sender\" nil 2 nil", Describe(await client.GetSmsTemplateAsync("tpl8823 sender", Ct)));
        foreach (var id in new[] { "tpl", "a b c", "a  b", "", " " })
        {
            await WantErrorAsync(() => client.GetSmsTemplateAsync(id, Ct), "IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender");
        }
        Assert.NotNull(await client.GetSmsTemplateAsync("a b ", Ct));
        Assert.Equal(before, fake.Requests.Count);
    }

    [Fact]
    public async Task QiniuBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(QiniuProps(), fake.Options(AliyunTime));
        Task<SmsSendResult> SendAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.SendSmsAsync(9, "13800000000", "tpl", Params("k", "\"v\""), Ct);
        }
        Assert.Equal("false \"BadToken\" \"bad token\" \"rid\" nil", Describe(await SendAsync("""{"error":"BadToken","message":"bad token","request_id":"rid"}""")));
        Assert.Equal("true nil nil nil \"m\"", Describe(await SendAsync("""{"error":"","message_id":"m"}""")));
        Assert.Equal("false nil nil nil nil", Describe(await SendAsync("{}")));
        Assert.Equal("true nil nil nil nil", Describe(await SendAsync("""{"message_id":null}""")));

        Task<SmsTemplateResult?> GetAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.GetSmsTemplateAsync("tpl-1", Ct);
        }
        foreach (var (status, want) in new[] { ("passed", "2"), ("reviewing", "1"), ("rejected", "3") })
        {
            var template = await GetAsync("{\"id\":\"tpl-1\",\"template\":\"t\",\"audit_status\":\"" + status + "\",\"reject_reason\":\"r\"}");
            Assert.Equal("\"tpl-1\" \"t\" " + want + " \"r\"", Describe(template));
        }
        // Java 的 String.format("未知审核状态(%str)", status) 在状态后多出字面量 "tr"
        await WantErrorAsync(() => GetAsync("""{"audit_status":"weird"}"""), "IllegalArgumentException: 未知审核状态(weirdtr)");
        await WantErrorAsync(() => GetAsync("""{"error":"NotFound","message":"x"}"""), "NullPointerException");
    }

    [Fact]
    public async Task DingTalkBranches()
    {
        await using var fake = new FakeChannel();
        var client = SmsClients.Create(DingTalkProps(), fake.Options(TencentTime, FixedSerialNo));
        Task<SmsSendResult> SendAsync(string response)
        {
            fake.Handler = Respond(200, response);
            return client.SendSmsAsync(1, "13800000000", "x", [], Ct);
        }
        foreach (var (response, want) in new[]
                 {
                     ("""{"errcode":310000,"errmsg":"sign not match"}""", "false \"310000\" nil nil"),
                     ("""{"errcode":"0","errorMsg":"ok"}""", "true \"0\" \"ok\" nil"),
                     ("""{"errcode":0.0}""", "false \"0.0\" nil nil"),
                     ("{}", "false nil nil nil"),
                     ("", "false nil nil nil"),
                     ("null", "false nil nil nil"),
                     ("""{"errcode":null}""", "false nil nil nil"),
                 })
        {
            Assert.Equal(want + " \"" + FixedSerialNo + "\"", Describe(await SendAsync(response)));
        }
        foreach (var response in new[] { "[1]", "not json", "\"x\"", " ", "<html>" + SecretMarker + "</html>" })
        {
            var exception = await Assert.ThrowsAsync<SmsChannelException>(() => SendAsync(response));
            Assert.Equal(NotJsonText, exception.Message);
        }
        // 内容里的模板参数：重复键只出现一次，值是 Java toString
        fake.Handler = Respond(200, """{"errcode":0}""");
        await client.SendSmsAsync(7, "m", "x", Params("a", "1", "b", """{"x":[1,null,"s"]}""", "a", "2.50", "c", "null"), Ct);
        Assert.Equal("""{"text":{"content":"【模拟短信】\n手机号：m\n短信日志编号：7\n模板参数：{a=2.5, b={x=[1, null, s]}, c=null}"},"msgtype":"text"}""",
            fake.Last.Body);

        // 模板与回调
        Assert.Equal("\"tpl\" \"\" 2 \"\"", Describe(await client.GetSmsTemplateAsync("tpl", Ct)));
        WantError(() => client.ParseReceiveStatus("[]"), "UnsupportedOperationException: 模拟短信客户端，暂时无需解析回调");
    }

    // ---------- 传输与响应 ----------

    [Fact]
    public async Task TransportFailuresUseFixedTextWithoutUrl()
    {
        // 连接被拒：先起服务拿到地址再关掉
        var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        var closedPort = ((IPEndPoint)probe.LocalEndpoint).Port;
        probe.Stop();
        var options = new SmsClientOptions(Shanghai, Now: () => TencentTime, RewriteUrl: raw => "http://127.0.0.1:" + closedPort.ToString(CultureInfo.InvariantCulture) + "/x");
        var client = SmsClients.Create(DingTalkProps(), options);
        var refused = await Assert.ThrowsAsync<SmsChannelException>(() => client.SendSmsAsync(1, "1", "x", [], Ct));
        Assert.Equal("连接短信渠道失败", refused.Message);
        Assert.False(refused.Timeout);

        // 超时
        await using var slow = new FakeChannel((_, _, token) => Task.Delay(Timeout.Infinite, token));
        var timeoutClient = SmsClients.Create(DingTalkProps(), slow.Options(TencentTime, timeout: TimeSpan.FromMilliseconds(200)));
        var timedOut = await Assert.ThrowsAsync<SmsChannelException>(() => timeoutClient.SendSmsAsync(1, "1", "x", [], Ct));
        Assert.Equal("请求短信渠道超时", timedOut.Message);
        Assert.True(timedOut.Timeout);

        // 调用方取消
        using var canceled = new CancellationTokenSource();
        await canceled.CancelAsync();
        var cancel = await Assert.ThrowsAsync<SmsChannelException>(() => timeoutClient.SendSmsAsync(1, "1", "x", [], canceled.Token));
        foreach (var leak in new[] { "127.0.0.1", SecretMarker })
        {
            Assert.DoesNotContain(leak, cancel.Message, StringComparison.Ordinal);
            Assert.DoesNotContain(leak, refused.Message, StringComparison.Ordinal);
        }
    }

    [Fact]
    public async Task NonJsonAndNonSuccessStatusResponses()
    {
        await using var fake = new FakeChannel();
        foreach (var props in new[] { AliyunProps(), TencentProps(), HuaweiProps(), QiniuProps(), DingTalkProps() })
        {
            var client = SmsClients.Create(props, fake.Options(TencentTime));
            // 网关错误页回显请求参数：不能出现在错误里
            fake.Handler = Respond(502, "<html>Bad Gateway " + SecretMarker + "</html>");
            var exception = await Assert.ThrowsAsync<SmsChannelException>(() => client.SendSmsAsync(1, "13800000000", "tpl", [], Ct));
            Assert.Equal(NotJsonText, exception.Message);
            // 空响应体
            if (props.Code != SmsChannels.DebugDingTalk)
            {
                fake.Handler = Respond(200, "");
                exception = await Assert.ThrowsAsync<SmsChannelException>(() => client.SendSmsAsync(1, "13800000000", "tpl", [], Ct));
                Assert.Equal(NotJsonText, exception.Message);
            }
        }

        // 非 2xx 但是 JSON：与 Hutool 一样照常解析
        var aliyun = SmsClients.Create(AliyunProps(), fake.Options(AliyunTime));
        fake.Handler = Respond(500, """{"Code":"isp.RAM_PERMISSION_DENY","Message":"denied"}""");
        Assert.Equal("false \"isp.RAM_PERMISSION_DENY\" \"denied\" nil nil", Describe(await aliyun.SendSmsAsync(1, "1", "T", [], Ct)));
    }

    [Fact]
    public async Task RedirectsAreNotFollowed()
    {
        await using var fake = new FakeChannel(Respond(302, "", "Location: /elsewhere\r\n"));
        var client = SmsClients.Create(AliyunProps(), fake.Options(AliyunTime));
        var exception = await Assert.ThrowsAsync<SmsChannelException>(() => client.SendSmsAsync(1, "1", "T", [], Ct));
        Assert.Equal(NotJsonText, exception.Message);
        Assert.Single(fake.Requests);
    }

    [Fact]
    public async Task OversizedResponseIsRejected()
    {
        await using var fake = new FakeChannel(async (_, stream, token) =>
        {
            var chunk = Encoding.ASCII.GetBytes(new string('a', 1 << 20));
            await stream.WriteAsync(Encoding.ASCII.GetBytes($"HTTP/1.1 200 OK\r\nContent-Length: {9 << 20}\r\nConnection: close\r\n\r\n"), token);
            for (var i = 0; i < 9; i++)
            {
                await stream.WriteAsync(chunk, token);
            }
        });
        var client = SmsClients.Create(AliyunProps(), fake.Options(AliyunTime));
        var exception = await Assert.ThrowsAsync<SmsChannelException>(() => client.SendSmsAsync(1, "1", "T", [], Ct));
        Assert.Equal("读取短信渠道响应失败", exception.Message);
    }

    [Fact]
    public void DefaultHttpSettings()
    {
        using var handler = SmsClients.CreateHandler();
        Assert.False(handler.AllowAutoRedirect);
        Assert.Equal(TimeSpan.FromSeconds(10), handler.ConnectTimeout);
        Assert.Equal(TimeSpan.FromSeconds(30), SmsClients.DefaultTimeout);
        Assert.Equal(8 << 20, SmsClients.MaxResponseBytes);
        // 默认的随机数是 UUID v4
        var transport = new SmsTransport(AliyunProps(), "k", "s", new SmsClientOptions(Shanghai));
        var (first, second) = (transport.Uuid(), transport.Uuid());
        Assert.NotEqual(first, second);
        Assert.Equal(36, first.Length);
        Assert.Equal('4', first[14]);
        Assert.True(Math.Abs((transport.Now() - DateTimeOffset.UtcNow).TotalMinutes) < 1);
    }

    // ---------- 创建客户端 ----------

    [Fact]
    public void NewClientAssertions()
    {
        static SmsChannelProperties With(string code, string? key, string? secret) => new(0, null, code, key, secret, null);
        foreach (var (props, want) in new[]
                 {
                     (With("OTHER", "k", "s"), "IllegalArgumentException: 渠道类型(null) 为空"),
                     (With("", "k", "s"), "IllegalArgumentException: 渠道类型(null) 为空"),
                     (With("aliyun", "k", "s"), "IllegalArgumentException: 渠道类型(null) 为空"),
                     (With(SmsChannels.Aliyun, null, "s"), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Aliyun, "", "s"), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Aliyun, "k", null), "IllegalArgumentException: apiSecret 不能为空"),
                     (With(SmsChannels.Aliyun, null, null), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Qiniu, "k", ""), "IllegalArgumentException: apiSecret 不能为空"),
                     (With(SmsChannels.DebugDingTalk, null, "s"), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Tencent, null, null), "IllegalArgumentException: apiSecret 不能为空"),
                     (With(SmsChannels.Tencent, null, "s"), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Tencent, "id", "s"), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"),
                     (With(SmsChannels.Tencent, "a b c", "s"), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"),
                     (With(SmsChannels.Tencent, "a  b", "s"), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"),
                     (With(SmsChannels.Huawei, null, "s"), "IllegalArgumentException: apiKey 不能为空"),
                     (With(SmsChannels.Huawei, "a b", null), "IllegalArgumentException: apiSecret 不能为空"),
                     (With(SmsChannels.Huawei, "ak", "s"), "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]"),
                     (With(SmsChannels.Huawei, "a b c", "s"), "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]"),
                 })
        {
            var exception = Assert.Throws<JavaException>(() => SmsClients.Create(props, new SmsClientOptions(Shanghai)));
            Assert.Equal(want, ErrorClass(exception));
        }
        foreach (var code in new[] { SmsChannels.Aliyun, SmsChannels.Qiniu, SmsChannels.DebugDingTalk })
        {
            Assert.NotNull(SmsClients.Create(With(code, "k", "s"), new SmsClientOptions(Shanghai)));
        }
    }

    [Theory]
    [InlineData("id app", "id", "app")]
    [InlineData(" id app", " id", "app")]
    [InlineData("id app ", "id app", "")]
    public void CombinedKeySplitsOnLastSpaceOfRawValue(string key, string first, string second)
    {
        var tencent = (TencentSmsClient)SmsClients.Create(new SmsChannelProperties(0, null, SmsChannels.Tencent, key, "s", null), new SmsClientOptions(Shanghai));
        Assert.Equal((first, second), (tencent.SecretId, tencent.SdkAppId));
        var huawei = (HuaweiSmsClient)SmsClients.Create(new SmsChannelProperties(0, null, SmsChannels.Huawei, key, "s", null), new SmsClientOptions(Shanghai));
        Assert.Equal((first, second), (huawei.AccessKey, huawei.Sender));
    }

    // ---------- 回调 ----------

    private static List<string> ParseReceive(ISmsClient client, string text) => client.ParseReceiveStatus(text).Select(Describe).ToList();

    private static ISmsClient Offline(SmsChannelProperties props, DateTimeOffset now) =>
        SmsClients.Create(props, new SmsClientOptions(Shanghai, Now: () => now));

    [Fact]
    public void AliyunReceiveStatus()
    {
        var client = Offline(AliyunProps(), AliyunTime);
        var got = ParseReceive(client,
            """[{"send_time":"2026-12-05 04:05:06","report_time":"2026-12-05 04:05:08","success":true,"err_msg":"用户接收成功","err_code":"DELIVERED","phone_number":"15601691300","sms_size":"1","biz_id":"b1","out_id":"1024"},"""
            + """{"report_time":"2026-12-05T04:05:09","success":"false","err_code":"MOBILE_NOT_ON_SERVICE","phone_number":"2","biz_id":"b2","out_id":9007199254740993},"""
            + """{"report_time":"bad","success":"yes","out_id":"x"},{"success":null,"out_id":null},{}, null]""");
        Assert.Equal(
        [
            "true \"DELIVERED\" \"用户接收成功\" \"15601691300\" 2026-12-05T04:05:08@Asia/Shanghai \"b1\" 1024",
            "false \"MOBILE_NOT_ON_SERVICE\" nil \"2\" 2026-12-05T04:05:09@Asia/Shanghai \"b2\" 9007199254740993",
            "true nil nil nil nil nil nil",
            "nil nil nil nil nil nil nil",
            "nil nil nil nil nil nil nil",
        ], got);
        Assert.Empty(ParseReceive(client, "[]"));
        foreach (var (text, error) in new[]
                 {
                     ("", "JSONException"), ("{}", "JSONException"), ("abc", "JSONException"), ("[", "JSONException"), ("null", "JSONException"),
                     ("[1]", "ClassCastException"), ("[\"x\"]", "ClassCastException"), ("[[]]", "ClassCastException"),
                 })
        {
            WantError(() => client.ParseReceiveStatus(text), error);
        }
    }

    [Fact]
    public void TencentReceiveStatus()
    {
        var client = Offline(TencentProps(), TencentTime);
        var got = ParseReceive(client,
            """[{"user_receive_time":"2026-12-05 04:05:08","nationcode":"86","mobile":"15601691300","report_status":"SUCCESS","errmsg":"DELIVRD","description":"用户短信送达成功","sid":"s1"},"""
            + """{"user_receive_time":"2026-12-05 04:05:09","mobile":"2","report_status":"FAIL","errmsg":"MK:0001","description":"失败","sid":"s2"},{}]""");
        Assert.Equal(
        [
            "true \"DELIVRD\" \"用户短信送达成功\" \"15601691300\" 2026-12-05T04:05:08@Asia/Shanghai \"s1\" nil",
            "false \"MK:0001\" \"失败\" \"2\" 2026-12-05T04:05:09@Asia/Shanghai \"s2\" nil",
            "false nil nil nil nil nil nil",
        ], got);
        foreach (var text in new[] { "", "{\"a\":1}", "not json", "[1]" })
        {
            Assert.Throws<JavaException>(() => client.ParseReceiveStatus(text));
        }
    }

    [Fact]
    public void HuaweiReceiveStatus()
    {
        var client = Offline(HuaweiProps(), AliyunTime);
        Assert.Equal(["true \"DELIVRD\" \"ok\" \"+8615601691300\" 2026-12-05T04:05:06@Asia/Shanghai \"m1\" 1024"],
            ParseReceive(client, "status=DELIVRD&statusDesc=ok&to=%2B8615601691300&smsMsgId=m1&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024"));
        // 带偏移的时间换成 UTC 墙上时间；状态不是 DELIVRD 时 Success 为 false（不是 nil）
        Assert.Equal(["false \"UNDELIV\" nil nil 2026-12-05T04:05:06@Asia/Shanghai nil -5"],
            ParseReceive(client, "status=UNDELIV&updateTime=2026-12-05T12%3A05%3A06%2B08%3A00&extend=-5"));
        foreach (var (text, error) in new[]
                 {
                     ("status=DELIVRD&extend=1", "NullPointerException: text"),
                     ("status=DELIVRD&updateTime=2026-12-05T04%3A05%3A06Z", "NumberFormatException: Cannot parse null string"),
                     ("updateTime=2026-12-05T04%3A05%3A06Z&extend=abc", "NumberFormatException: For input string: \"abc\""),
                     ("updateTime=2026-12-05T04%3A05%3A06Z&extend=9223372036854775808", "NumberFormatException: For input string: \"9223372036854775808\""),
                     ("updateTime=2026-12-05+04%3A05%3A06Z&extend=1", "DateTimeParseException"),
                     ("updateTime=2026-12-05T04%3A05%3A06&extend=1", "DateTimeParseException"),
                     ("updateTime=&extend=1", "DateTimeParseException"),
                     ("", "NullPointerException: text"),
                     ("updateTime=2026-12-05T04:05:06Z&updateTime=bad&extend=1", "DateTimeParseException"),
                     ("updateTime=2026-12-05T04:05:06Z&extend=1&extend=2x", "NumberFormatException"),
                     ("https://example.com/cb", "NullPointerException: text"),
                 })
        {
            WantError(() => client.ParseReceiveStatus(text), error);
        }
        // 最后一个同名参数生效
        Assert.Equal(["false nil nil nil 2026-12-05T04:05:06@Asia/Shanghai nil 2"],
            ParseReceive(client, "updateTime=bad&updateTime=2026-12-05T04:05:06Z&extend=1&extend=2"));
    }

    [Fact]
    public void QiniuReceiveStatus()
    {
        var client = Offline(QiniuProps(), AliyunTime);
        Assert.Equal(
        [
            "true nil \"DELIVRD\" \"15601691300\" 2025-12-05T12:05:08@Asia/Shanghai \"m1\" 1024",
            "false nil \"REJECTD\" \"2\" 2025-12-05T12:05:09@Asia/Shanghai \"m2\" 7",
        ], ParseReceive(client, """{"items":[{"status":"DELIVRD","mobile":"15601691300","delivrd_at":1764907508,"message_id":"m1","seq":"1024","extra":1},"""
                                + """{"status":"REJECTD","mobile":"2","delivrd_at":"1764907509","message_id":"m2","seq":7}]}"""));
        // 没有 items 与 items 为空：convertList 返回空列表
        foreach (var text in new[] { "{}", """{"items":null}""", """{"items":[]}""" })
        {
            Assert.Empty(ParseReceive(client, text));
        }
        foreach (var (text, error) in new[]
                 {
                     ("", "JSONException"), ("[]", "JSONException"), ("abc", "JSONException"),
                     ("""{"items":5}""", "JSONException"), ("""{"items":{"a":1}}""", "ClassCastException"), ("""{"items":"abc"}""", "JSONException"),
                     ("""{"items":[1]}""", "ClassCastException"),
                     ("""{"items":[null]}""", "ClassCastException"),
                     ("""{"items":[{"status":"DELIVRD"}]}""", "NullPointerException"),
                     ("""{"items":[{"delivrd_at":"x"}]}""", "NullPointerException"),
                     ("""{"items":[{"delivrd_at":9e18}]}""", "DateTimeException"),
                 })
        {
            WantError(() => client.ParseReceiveStatus(text), error);
        }
        // 1e30 取低 64 位后的秒数：不抛未处理的异常类型
        try
        {
            client.ParseReceiveStatus("""{"items":[{"delivrd_at":1e30}]}""");
        }
        catch (JavaException)
        {
        }
        // items 是 JSON 数组文本时按数组解析（Hutool getJSONArray 的行为）
        Assert.Single(ParseReceive(client, """{"items":"[{\"status\":\"DELIVRD\",\"delivrd_at\":1764907508}]"}"""));
    }
}
