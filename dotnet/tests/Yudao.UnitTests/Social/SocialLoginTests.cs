using System.Collections.Concurrent;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using System.Text.Json.Nodes;
using System.Web;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Module.System.Social.Provider;
using static Yudao.UnitTests.Social.SocialProviderTests;

namespace Yudao.UnitTests.Social;

/// <summary>
/// 各平台换码与取用户、state 校验、出站请求的加固（用例同 Go <c>social/provider/login_test.go</c>）。平台由内存 HttpMessageHandler 代替；
/// 重定向与网络错误用本机回环端口验证默认的 SocketsHttpHandler 配置。
/// </summary>
public class SocialLoginTests
{
    private const string Binding = "1:2:20:7";

    /// <summary>记录每次请求的方法、路径、Host 与请求体，按 handler 返回状态码与响应体。</summary>
    private sealed class FakePlatform(Func<HttpRequestMessage, string, (int Status, string Body)> handler) : HttpMessageHandler
    {
        public ConcurrentQueue<(string Method, string Path, string Host)> Calls { get; } = new();

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var body = request.Content is null ? "" : await request.Content.ReadAsStringAsync(cancellationToken);
            Calls.Enqueue((request.Method.Method, request.RequestUri!.AbsolutePath, request.Headers.Host ?? ""));
            var (status, text) = handler(request, body);
            return new HttpResponseMessage((HttpStatusCode)status) { Content = new StringContent(text, Encoding.UTF8, "application/json") };
        }

        public bool Called(string path) => Calls.Any(call => call.Path == path);

        public SocialPlatformClient Client(ISocialStateStore store, ILogger? logger = null) =>
            new(this, "http://127.0.0.1:9/", store, logger ?? NullLogger.Instance);
    }

    internal sealed class CapturingLogger : ILogger
    {
        public ConcurrentQueue<string> Messages { get; } = new();

        public string Text => string.Join("\n", Messages);

        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            Messages.Enqueue(formatter(state, exception) + (exception is null ? "" : " " + exception));
    }

    private static MemStore StateStore(string state)
    {
        var store = new MemStore();
        store.Data[state] = Binding;
        return store;
    }

    private static SocialAuthRequest Req(SocialSource source, SocialCredentials cred, string redirect = "") => new(source, cred, redirect);

    private static string Query(HttpRequestMessage request, string key) => HttpUtility.ParseQueryString(request.RequestUri!.Query)[key] ?? "";

    [Fact]
    public async Task DingTalkLogin()
    {
        var fake = new FakePlatform((request, body) =>
        {
            switch (request.RequestUri!.AbsolutePath)
            {
                case "/v1.0/oauth2/userAccessToken":
                    Assert.Equal(HttpMethod.Post, request.Method);
                    Assert.Equal("application/json", request.Content!.Headers.ContentType!.MediaType);
                    Assert.Equal("""{"clientId":"cid","clientSecret":"sec","code":"the-code","grantType":"authorization_code"}""", body);
                    return (200, """{"accessToken":"AT","refreshToken":"RT","expireIn":7200,"corpId":"corp"}""");
                case "/v1.0/contact/users/me":
                    Assert.Equal("AT", request.Headers.GetValues("x-acs-dingtalk-access-token").Single());
                    return (200, """{"openId":"oid","unionId":"uid","nick":"昵称","avatarUrl":"http://a/b.png","mobile":"1","code":"x"}""");
                default:
                    return (404, "");
            }
        });
        using var client = fake.Client(StateStore("st"));
        var user = await client.LoginAsync(Req(SocialSource.DingTalkV2, new SocialCredentials("cid", "sec")), "the-code", "st", Binding);
        Assert.Equal("uid", user.Uuid);
        Assert.Equal("昵称", user.Nickname);
        Assert.Equal("http://a/b.png", user.Avatar);
        Assert.All(fake.Calls, call => Assert.Equal("api.dingtalk.com", call.Host));
        const string WantToken = "{\"accessToken\":null,\"expireIn\":7200,\"refreshToken\":null,\"refreshTokenExpireIn\":0,\"uid\":null,"
            + "\"openId\":\"oid\",\"accessCode\":null,\"unionId\":\"uid\",\"scope\":null,\"tokenType\":null,\"idToken\":null,"
            + "\"macAlgorithm\":null,\"macKey\":null,\"code\":null,\"snapshotUser\":false,\"oauthToken\":null,\"oauthTokenSecret\":null,"
            + "\"userId\":null,\"screenName\":null,\"oauthCallbackConfirmed\":null,\"username\":null,\"corpId\":\"corp\"}";
        Assert.Equal(WantToken, SocialJson.RawTokenJson(user.Token));
        Assert.Equal("AT", user.Token.AccessToken);
        Assert.Equal("""{"avatarUrl":"http://a/b.png","mobile":"1","nick":"昵称","openId":"oid","unionId":"uid"}""",
            SocialJson.RawUserInfoJson(user.RawUserInfo));
    }

    [Fact]
    public async Task DingTalkErrorsDoNotLeakPlatformText()
    {
        var cred = new SocialCredentials("cid", "sec");
        var fake = new FakePlatform((_, _) => (200, """{"code":"InvalidAuthenticationCode","message":"secret detail 1.2.3.4","requestid":"r"}"""));
        using (var client = fake.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.DingTalkV2, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台返回错误（错误码 InvalidAuthenticationCode） [DINGTALK_V2]");
        }
        var fake2 = new FakePlatform((_, _) => (200, """{"code":"bad code, hint: [x]"}"""));
        using (var client = fake2.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.DingTalkV2, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台返回错误 [DINGTALK_V2]");
        }
    }

    [Fact]
    public async Task DingTalkMissingUserIdLeavesUuidEmpty()
    {
        var fake = new FakePlatform((request, _) => request.RequestUri!.AbsolutePath == "/v1.0/oauth2/userAccessToken"
            ? (200, """{"accessToken":"AT"}""")
            : (200, """{"nick":"n"}"""));
        using var client = fake.Client(StateStore("st"));
        var user = await client.LoginAsync(Req(SocialSource.DingTalkV2, new SocialCredentials("cid", "sec")), "c", "st", Binding);
        Assert.Equal("", user.Uuid);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task WeComLogin(bool withTicket)
    {
        var fake = new FakePlatform((request, body) =>
        {
            switch (request.RequestUri!.AbsolutePath)
            {
                case "/cgi-bin/gettoken":
                    Assert.Equal("ww id", Query(request, "corpid"));
                    Assert.Equal("sec&1", Query(request, "corpsecret"));
                    Assert.Contains("corpid=ww+id&corpsecret=sec%261", request.RequestUri.Query, StringComparison.Ordinal);
                    return (200, """{"errcode":0,"errmsg":"ok","access_token":"AT","expires_in":7200}""");
                case "/cgi-bin/user/getuserinfo":
                    Assert.Equal("AT", Query(request, "access_token"));
                    Assert.Equal("c&d", Query(request, "code"));
                    return (200, withTicket ? """{"errcode":0,"UserId":"zhang","user_ticket":"TICKET"}""" : """{"errcode":0,"UserId":"zhang"}""");
                case "/cgi-bin/user/get":
                    Assert.Equal("zhang", Query(request, "userid"));
                    return (200, """{"errcode":0,"userid":"zhang","alias":"张","avatar":"http://a/1"}""");
                case "/cgi-bin/auth/getuserdetail":
                    Assert.Equal("AT", Query(request, "access_token"));
                    Assert.Equal("""{"user_ticket":"TICKET"}""", body);
                    return (200, """{"errcode":0,"mobile":"13800000000","avatar":"http://a/2"}""");
                default:
                    return (404, "");
            }
        });
        using var client = fake.Client(StateStore("st"));
        var user = await client.LoginAsync(Req(SocialSource.WeChatEnterprise, new SocialCredentials("ww id", "sec&1", "1000")), "c&d", "st", Binding);
        Assert.Equal("zhang", user.Uuid);
        Assert.Equal("张", user.Nickname);
        Assert.Equal("c&d", user.Token.Code);
        Assert.Equal(7200, user.Token.ExpireIn);
        Assert.All(fake.Calls, call => Assert.Equal("qyapi.weixin.qq.com", call.Host));
        Assert.Equal(withTicket, fake.Called("/cgi-bin/auth/getuserdetail"));
        // 头像在合并敏感信息之后取，敏感信息覆盖同名键，与原始数据一致
        var wantAvatar = withTicket ? "http://a/2" : "http://a/1";
        Assert.Equal(wantAvatar, user.Avatar);
        Assert.Equal(wantAvatar, user.RawUserInfo!["avatar"]!.GetValue<string>());
    }

    [Fact]
    public async Task WeComErrors()
    {
        var cred = new SocialCredentials("ww", "sec", "1");
        var fake = new FakePlatform((_, _) => (200, """{"errcode":40001,"errmsg":"invalid credential, hint: [abc], from ip: 1.2.3.4"}"""));
        using (var client = fake.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.WeChatEnterprise, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]");
        }
        // 没有 UserId（如非企业成员）
        var fake2 = new FakePlatform((request, _) => request.RequestUri!.AbsolutePath == "/cgi-bin/gettoken"
            ? (200, """{"errcode":0,"access_token":"AT"}""")
            : (200, """{"errcode":0,"OpenId":"o","DeviceId":"d"}"""));
        using (var client = fake2.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.WeChatEnterprise, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusUnidentifiedPlatform, "Unidentified platform [WECHAT_ENTERPRISE]");
        }
        Assert.False(fake2.Called("/cgi-bin/user/get"));
    }

    [Fact]
    public async Task WeChatMpLogin()
    {
        var fake = new FakePlatform((request, _) =>
        {
            switch (request.RequestUri!.AbsolutePath)
            {
                case "/sns/oauth2/access_token":
                    Assert.Equal("wx1", Query(request, "appid"));
                    Assert.Equal("sec", Query(request, "secret"));
                    Assert.Equal("c", Query(request, "code"));
                    Assert.Equal("authorization_code", Query(request, "grant_type"));
                    return (200, """{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_userinfo","is_snapshotuser":1}""");
                case "/sns/userinfo":
                    Assert.Equal("AT", Query(request, "access_token"));
                    Assert.Equal("OID", Query(request, "openid"));
                    Assert.Equal("zh_CN", Query(request, "lang"));
                    return (200, """{"openid":"OID","nickname":"昵","headimgurl":"http://h","unionid":"UNION"}""");
                default:
                    return (404, "");
            }
        });
        using var client = fake.Client(StateStore("st"));
        var user = await client.LoginAsync(Req(SocialSource.WeChatMp, new SocialCredentials("wx1", "sec")), "c", "st", Binding);
        Assert.Equal("OID", user.Uuid);
        Assert.Equal("昵", user.Nickname);
        Assert.Equal("http://h", user.Avatar);
        Assert.Equal("UNION", user.Token.UnionId);
        Assert.True(user.Token.SnapshotUser);
        Assert.All(fake.Calls, call => Assert.Equal("api.weixin.qq.com", call.Host));
    }

    [Fact]
    public async Task WeChatMpSnsapiBaseSkipsUserInfo()
    {
        var fake = new FakePlatform((request, _) =>
        {
            Assert.Equal("/sns/oauth2/access_token", request.RequestUri!.AbsolutePath);
            return (200, """{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_base"}""");
        });
        using var client = fake.Client(StateStore("st"));
        var user = await client.LoginAsync(Req(SocialSource.WeChatMp, new SocialCredentials("wx1", "sec")), "c", "st", Binding);
        Assert.Equal("OID", user.Uuid);
        Assert.Null(user.Nickname);
        Assert.Null(user.Avatar);
        var raw = Assert.IsType<JsonObject>(user.RawUserInfo);
        Assert.False(raw.ContainsKey("uid"));
        Assert.Equal("AT", raw["accessToken"]!.GetValue<string>());
        Assert.Equal("""{"expireIn":7200,"openId":"OID","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}""",
            SocialJson.RawUserInfoJson(user.RawUserInfo));
    }

    [Theory]
    [InlineData("""{"errcode":40029,"errmsg":"invalid code, rid: 6123"}""", 40029)]
    [InlineData("""{"errcode":0,"errmsg":"ok"}""", 0)]
    public async Task WeChatMpErrcodeAlwaysFails(string body, int code)
    {
        var fake = new FakePlatform((_, _) => (200, body));
        using var client = fake.Client(StateStore("st"));
        var e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.LoginAsync(Req(SocialSource.WeChatMp, new SocialCredentials("wx1", "sec")), "c", "st", Binding));
        AssertAuthError(e, code, $"社交平台返回错误（错误码 {code}）");
    }

    [Fact]
    public async Task WeChatMiniProgramLoginIgnoresState()
    {
        var fake = new FakePlatform((request, _) =>
        {
            Assert.Equal("/sns/jscode2session", request.RequestUri!.AbsolutePath);
            Assert.Equal("wxm", Query(request, "appid"));
            Assert.Equal("sec", Query(request, "secret"));
            Assert.Equal("c", Query(request, "js_code"));
            Assert.Equal("authorization_code", Query(request, "grant_type"));
            return (200, """{"openid":"OID","session_key":"SK","unionid":"UN"}""");
        });
        var store = new MemStore();
        using (var client = fake.Client(store))
        {
            var user = await client.LoginAsync(Req(SocialSource.WeChatMiniProgram, new SocialCredentials("wxm", "sec")), "c", "", "");
            Assert.Equal("OID", user.Uuid);
            Assert.Equal("", user.Nickname);
            Assert.Equal("", user.Avatar);
            Assert.Null(user.RawUserInfo);
            Assert.Equal("SK", user.Token.AccessToken);
            Assert.Equal("UN", user.Token.UnionId);
            var rawToken = SocialJson.RawTokenJson(user.Token);
            Assert.DoesNotContain("SK", rawToken, StringComparison.Ordinal);
            Assert.Contains("\"accessToken\":null", rawToken, StringComparison.Ordinal);
            Assert.Contains("\"openId\":\"OID\"", rawToken, StringComparison.Ordinal);
            Assert.Equal("null", SocialJson.RawUserInfoJson(user.RawUserInfo));
        }
        var fake2 = new FakePlatform((_, _) => (200, """{"errcode":40029,"errmsg":"invalid code"}"""));
        using (var client = fake2.Client(store))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() =>
                client.LoginAsync(Req(SocialSource.WeChatMiniProgram, new SocialCredentials("wxm", "sec")), "c", "", ""));
            AssertAuthError(e, 40029, "社交平台返回错误（错误码 40029）");
        }
    }

    [Fact]
    public async Task LoginPreChecks()
    {
        var fake = new FakePlatform((request, _) => throw new InvalidOperationException("不应请求平台: " + request.RequestUri));
        var cred = new SocialCredentials("cid", "sec");
        var store = StateStore("st");
        using var client = fake.Client(store);
        async Task ExpectAsync(SocialAuthRequest request, string code, string state, int status, string message, string binding = Binding)
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(request, code, state, binding));
            AssertAuthError(e, status, message);
        }
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "", "st", SocialAuthException.StatusIllegalCode, "Illegal code [DINGTALK_V2]");
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "c", "", SocialAuthException.StatusIllegalState, "Illegal state [DINGTALK_V2]");
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "c", "other", SocialAuthException.StatusIllegalState, "Illegal state [DINGTALK_V2]");
        // 上下文不符不消耗 state
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "c", "st", SocialAuthException.StatusIllegalState, "Illegal state [DINGTALK_V2]",
            "9:2:20:7");
        Assert.True(store.Data.ContainsKey("st"));
        // 超长 state 不查缓存：即使缓存里恰有该键也判非法且不消耗；恰好上限的仍正常消费
        var (tooLong, edge) = (new string('s', SocialPlatformClient.MaxStateBytes + 1), new string('s', SocialPlatformClient.MaxStateBytes));
        store.Data[tooLong] = Binding;
        store.Data[edge] = Binding;
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "c", tooLong, SocialAuthException.StatusIllegalState, "Illegal state [DINGTALK_V2]");
        Assert.True(store.Data.ContainsKey(tooLong));
        await ExpectAsync(Req(SocialSource.Gitee, cred, "https://x/cb"), "c", edge, SocialAuthException.StatusFailure,
            "暂不支持该平台的授权码登录 [GITEE]");
        Assert.False(store.Data.ContainsKey(edge));
        store.Data.Remove(tooLong);
        // 没有回调地址的平台：Illegal redirect uri
        foreach (var (source, name) in new[]
                 {
                     (SocialSource.Gitee, "GITEE"), (SocialSource.WeChatOpen, "WECHAT_OPEN"), (SocialSource.QQ, "QQ"), (SocialSource.Weibo, "WEIBO"),
                 })
        {
            await ExpectAsync(Req(source, cred), "c", "st", SocialAuthException.StatusIllegalRedirectUri, $"Illegal redirect uri [{name}]");
        }
        await ExpectAsync(Req(SocialSource.DingTalkV2, new SocialCredentials("x", "")), "c", "st", SocialAuthException.StatusParameterIncomplete,
            "Parameter incomplete [DINGTALK_V2]");
        // 支付宝：忽略回调地址与 state，仍不支持
        await ExpectAsync(Req(SocialSource.Alipay, cred), "c", "", SocialAuthException.StatusFailure, "暂不支持该平台的授权码登录 [ALIPAY]");
        await ExpectAsync(Req(SocialSource.Gitee, cred, "https://x/cb"), "c", "st", SocialAuthException.StatusFailure, "暂不支持该平台的授权码登录 [GITEE]");
        Assert.False(store.Data.ContainsKey("st"));
        // 一个 state 只能用一次
        await ExpectAsync(Req(SocialSource.DingTalkV2, cred), "c", "st", SocialAuthException.StatusIllegalState, "Illegal state [DINGTALK_V2]");
        Assert.Empty(fake.Calls);
    }

    [Theory]
    [InlineData("<html>nope TOPSECRET</html>")]
    [InlineData("[1]")]
    [InlineData("\"x\"")]
    [InlineData("")]
    [InlineData("{\"a\":1} x")]
    public async Task NonJsonResponse(string body)
    {
        var logger = new CapturingLogger();
        var fake = new FakePlatform((_, _) => (200, body));
        using var client = fake.Client(StateStore("st"), logger);
        var e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.LoginAsync(Req(SocialSource.WeChatEnterprise, new SocialCredentials("ww", "TOPSECRET", "1")), "c", "st", Binding));
        AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]");
        Assert.DoesNotContain("nope", logger.Text, StringComparison.Ordinal);
        Assert.DoesNotContain("TOPSECRET", logger.Text, StringComparison.Ordinal);
    }

    /// <summary>与 JustAuth 一样不看状态码：非 2xx 的 JSON 按平台错误码处理；响应体超过 8 MiB 为固定的「社交平台响应过大」。</summary>
    [Fact]
    public async Task NonSuccessStatusAndLargeBody()
    {
        var cred = new SocialCredentials("ww", "s", "1");
        var fake = new FakePlatform((_, _) => (500, """{"errcode":40029,"errmsg":"invalid code, hint: [x] from ip: 1.2.3.4"}"""));
        using (var client = fake.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.WeChatEnterprise, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台返回错误（错误码 40029） [WECHAT_ENTERPRISE]");
        }
        var big = new FakePlatform((_, _) => (200, "{\"errcode\":0,\"pad\":\"" + new string('x', SocialPlatformClient.MaxResponseBytes) + "\"}"));
        using (var client = big.Client(StateStore("st")))
        {
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.WeChatEnterprise, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台响应过大 [WECHAT_ENTERPRISE]");
        }
    }

    // ---------- 默认 SocketsHttpHandler：本机回环端口 ----------

    /// <summary>本机回环上的最小 HTTP 服务：每个连接读完请求头后写入固定的原始响应并关闭，记录请求头。</summary>
    private sealed class RawServer : IAsyncDisposable
    {
        private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
        private readonly CancellationTokenSource _stop = new();
        private readonly Task _loop;

        public RawServer(string rawResponse)
        {
            _listener.Start();
            _loop = Task.Run(async () =>
            {
                while (!_stop.IsCancellationRequested)
                {
                    TcpClient connection;
                    try
                    {
                        connection = await _listener.AcceptTcpClientAsync(_stop.Token);
                    }
                    catch (OperationCanceledException)
                    {
                        return;
                    }
                    using (connection)
                    {
                        var stream = connection.GetStream();
                        var buffer = new byte[8192];
                        var received = new StringBuilder();
                        while (!received.ToString().Contains("\r\n\r\n", StringComparison.Ordinal))
                        {
                            var read = await stream.ReadAsync(buffer, _stop.Token);
                            if (read == 0)
                            {
                                break;
                            }
                            received.Append(Encoding.ASCII.GetString(buffer, 0, read));
                        }
                        Requests.Enqueue(received.ToString());
                        await stream.WriteAsync(Encoding.UTF8.GetBytes(rawResponse), _stop.Token);
                    }
                }
            });
        }

        public string BaseUrl => "http://127.0.0.1:" + ((IPEndPoint)_listener.LocalEndpoint).Port;

        public ConcurrentQueue<string> Requests { get; } = new();

        public async ValueTask DisposeAsync()
        {
            await _stop.CancelAsync();
            _listener.Stop();
#pragma warning disable VSTHRD003 // _loop 是本服务自己用 Task.Run 启动的接收循环，不涉及同步上下文
            await _loop;
#pragma warning restore VSTHRD003
            _stop.Dispose();
        }
    }

    private static string Raw(int status, string reason, string headers, string body) =>
        $"HTTP/1.1 {status} {reason}\r\n{headers}Content-Length: {Encoding.UTF8.GetByteCount(body)}\r\nConnection: close\r\n\r\n{body}";

    /// <summary>不跟随重定向（含无法解析的 Location）：3xx 按普通响应处理（非 JSON 失败），运行日志不出现 Location 原文。</summary>
    [Fact]
    public async Task RedirectsAreNotFollowed()
    {
        await using var target = new RawServer(Raw(200, "OK", "Content-Type: application/json\r\n", """{"errcode":0}"""));
        await using var redirect = new RawServer(Raw(302, "Found", $"Location: {target.BaseUrl}/evil\r\n", ""));
        await using var broken = new RawServer(Raw(302, "Found", "Location: http://[::1%zz-LEAKED-LOCATION/\r\n", ""));
        var cred = new SocialCredentials("ww", "s", "1");
        foreach (var server in new[] { redirect, broken })
        {
            var logger = new CapturingLogger();
            using var client = new SocialPlatformClient(null, server.BaseUrl, StateStore("st"), logger);
            var e = await Assert.ThrowsAsync<SocialAuthException>(() => client.LoginAsync(Req(SocialSource.WeChatEnterprise, cred), "c", "st", Binding));
            AssertAuthError(e, SocialAuthException.StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]");
            Assert.DoesNotContain("LEAKED", logger.Text, StringComparison.Ordinal);
            Assert.Contains("status=302", logger.Text, StringComparison.Ordinal);
            Assert.Single(server.Requests);
        }
        Assert.Empty(target.Requests);
    }

    /// <summary>网络错误：固定文案，运行日志只有分类，不记密钥、授权码与地址。</summary>
    [Fact]
    public async Task NetworkFailureLogsOnlyCategory()
    {
        var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        var closedPort = ((IPEndPoint)probe.LocalEndpoint).Port;
        probe.Stop();
        var logger = new CapturingLogger();
        using var client = new SocialPlatformClient(null, "http://127.0.0.1:" + closedPort, StateStore("st"), logger);
        var e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.LoginAsync(Req(SocialSource.WeChatEnterprise, new SocialCredentials("ww", "TOPSECRET", "1")), "CODE123", "st", Binding));
        AssertAuthError(e, SocialAuthException.StatusFailure, "请求社交平台失败 [WECHAT_ENTERPRISE]");
        Assert.NotEmpty(logger.Messages);
        foreach (var leak in new[] { "TOPSECRET", "CODE123", "corpsecret", "127.0.0.1:" })
        {
            Assert.DoesNotContain(leak, logger.Text, StringComparison.Ordinal);
        }
    }

    /// <summary>Host 头保留平台域名，路径与查询串不变（测试开关改发到本机）。</summary>
    [Fact]
    public async Task BaseOverrideKeepsPlatformHost()
    {
        await using var server = new RawServer(Raw(200, "OK", "Content-Type: application/json\r\n", """{"errcode":40001}"""));
        using var client = new SocialPlatformClient(null, server.BaseUrl + "/", StateStore("st"), NullLogger.Instance);
        await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.LoginAsync(Req(SocialSource.WeChatEnterprise, new SocialCredentials("ww", "s", "1")), "c", "st", Binding));
        var lines = Assert.Single(server.Requests).Split("\r\n");
        Assert.Equal("GET /cgi-bin/gettoken?corpid=ww&corpsecret=s HTTP/1.1", lines[0]);
        Assert.Contains("Host: qyapi.weixin.qq.com", lines);
    }
}
