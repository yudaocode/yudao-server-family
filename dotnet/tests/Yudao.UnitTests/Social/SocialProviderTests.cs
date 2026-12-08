using System.Net.Http;
using System.Net.Sockets;
using System.Text.Json.Nodes;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Module.System.Social.Provider;

namespace Yudao.UnitTests.Social;

/// <summary>
/// 社交平台授权地址、构造检查、编码与原始数据脱敏（规则与用例同 Go <c>social/provider</c> 的 authorize、request、sanitize 测试）。
/// </summary>
public class SocialProviderTests
{
    /// <summary>内存版 state 存储，语义同 Redis 版：值一致才删除并通过，不一致不消耗。</summary>
    internal sealed class MemStore : ISocialStateStore
    {
        private readonly Lock _lock = new();

        public Dictionary<string, string> Data { get; } = [];

        public Task SaveAsync(string state, string binding)
        {
            lock (_lock)
            {
                Data[state] = binding;
            }
            return Task.CompletedTask;
        }

        public Task<bool> ConsumeAsync(string state, string binding)
        {
            lock (_lock)
            {
                return Task.FromResult(Data.TryGetValue(state, out var value) && value == binding && Data.Remove(state));
            }
        }
    }

    internal static void AssertAuthError(SocialAuthException e, int code, string message)
    {
        Assert.Equal(code, e.Code);
        Assert.Equal(message, e.Message);
    }

    private static readonly Dictionary<string, SocialSource> ProbeSources = new()
    {
        ["GITEE"] = SocialSource.Gitee,
        ["DINGTALK"] = SocialSource.DingTalkV2,
        ["WECHAT_ENTERPRISE"] = SocialSource.WeChatEnterprise,
        ["WECHAT_MP"] = SocialSource.WeChatMp,
        ["WECHAT_OPEN"] = SocialSource.WeChatOpen,
        ["QQ"] = SocialSource.QQ,
        ["WEIBO"] = SocialSource.Weibo,
    };

    /// <summary>
    /// testdata/authorize-probe.txt 由 JustAuth 1.16.7 实际生成（与 Go 同一份），每行 case|client_id|agent_id|redirect_uri|state|authorize_url。
    /// JustAuth 不编码 client_id、agentid，这里（同 Go、Rust）编码，所以把期望里的原文替换为编码值；其它部分逐字符一致。
    /// </summary>
    [Fact]
    public async Task AuthorizeUrlMatchesJustAuthProbe()
    {
        var seen = new Dictionary<string, int>();
        foreach (var line in await File.ReadAllLinesAsync(Path.Combine(AppContext.BaseDirectory, "Social", "testdata", "authorize-probe.txt"),
                     TestContext.Current.CancellationToken))
        {
            var fields = line.Split('|');
            Assert.Equal(6, fields.Length);
            var (name, clientId, agentId, redirect, state, want) = (fields[0], fields[1], fields[2], fields[3], fields[4], fields[5]);
            seen[name] = seen.GetValueOrDefault(name) + 1;
            want = ReplaceFirst(want, "client_id=" + clientId, "client_id=" + SocialPlatformClient.FormEncode(clientId));
            want = ReplaceFirst(want, "appid=" + clientId, "appid=" + SocialPlatformClient.FormEncode(clientId));
            want = ReplaceFirst(want, "agentid=" + agentId, "agentid=" + SocialPlatformClient.FormEncode(agentId));

            var store = new MemStore();
            using var client = new SocialPlatformClient(null, null, store, NullLogger.Instance);
            var request = new SocialAuthRequest(ProbeSources[name], new SocialCredentials(clientId, "secret", agentId), redirect);
            var got = await client.AuthorizeUrlAsync(request, state, "1:1:" + name);
            Assert.Equal(want, got);
            Assert.Equal("1:1:" + name, store.Data[state]);
        }
        Assert.Equal(7, seen.Count);
        Assert.All(seen.Values, count => Assert.Equal(4, count));
    }

    private static string ReplaceFirst(string text, string old, string replacement)
    {
        var index = text.IndexOf(old, StringComparison.Ordinal);
        return index < 0 ? text : string.Concat(text.AsSpan(0, index), replacement, text.AsSpan(index + old.Length));
    }

    [Fact]
    public async Task AuthorizeUrlUnsupportedAndInvalid()
    {
        var store = new MemStore();
        using var client = new SocialPlatformClient(null, null, store, NullLogger.Instance);
        var cred = new SocialCredentials("id", "s", "1", "k");
        foreach (var source in new[] { SocialSource.WeChatMiniProgram, SocialSource.Alipay })
        {
            Assert.Null(await client.AuthorizeUrlAsync(new SocialAuthRequest(source, cred, ""), "st", "b"));
        }
        Assert.Empty(store.Data);
        var e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.AuthorizeUrlAsync(new SocialAuthRequest(SocialSource.Gitee, cred, "ftp://x"), "st", "b"));
        AssertAuthError(e, SocialAuthException.StatusIllegalRedirectUri, "Illegal redirect uri [GITEE]");
        e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.AuthorizeUrlAsync(new SocialAuthRequest(SocialSource.DingTalkV2, new SocialCredentials("id", ""), ""), "st", "b"));
        AssertAuthError(e, SocialAuthException.StatusParameterIncomplete, "Parameter incomplete [DINGTALK_V2]");
        e = await Assert.ThrowsAsync<SocialAuthException>(() =>
            client.AuthorizeUrlAsync(new SocialAuthRequest(SocialSource.WeChatEnterprise, new SocialCredentials("id", "s"), ""), "st", "b"));
        AssertAuthError(e, SocialAuthException.StatusParameterIncomplete, "Parameter incomplete [WECHAT_ENTERPRISE]");
        Assert.Empty(store.Data);
    }

    [Fact]
    public void CheckRedirectUriPrefixes()
    {
        var cred = new SocialCredentials("id", "s");
        foreach (var uri in new[] { "http://x", "https://x", "http%3A%2F%2Fx", "https%3A%2F%2Fx" })
        {
            SocialPlatformClient.Check(SocialSource.Gitee, cred, uri);
        }
        foreach (var uri in new[] { "", "ftp://x", "HTTP://x" })
        {
            var e = Assert.Throws<SocialAuthException>(() => SocialPlatformClient.Check(SocialSource.Gitee, cred, uri));
            AssertAuthError(e, SocialAuthException.StatusIllegalRedirectUri, "Illegal redirect uri [GITEE]");
        }
        foreach (var source in new[] { SocialSource.DingTalkV2, SocialSource.WeChatMp, SocialSource.WeChatMiniProgram, SocialSource.Alipay })
        {
            SocialPlatformClient.Check(source, cred, "");
        }
    }

    [Fact]
    public void SocialTypeMapping()
    {
        var names = new Dictionary<int, string>
        {
            [10] = "GITEE",
            [20] = "DINGTALK_V2",
            [30] = "WECHAT_ENTERPRISE",
            [31] = "WECHAT_MP",
            [32] = "WECHAT_OPEN",
            [34] = "WECHAT_MINI_PROGRAM",
            [40] = "ALIPAY",
            [50] = "QQ",
            [60] = "WEIBO",
        };
        foreach (var (type, name) in names)
        {
            Assert.Equal(name, SocialSources.Of(type)?.Name());
        }
        Assert.Null(SocialSources.Of(99));
    }

    [Fact]
    public void CredentialsComplete()
    {
        Assert.True(new SocialCredentials("a", "b").Complete(SocialSource.Gitee));
        Assert.False(new SocialCredentials(" ", "b").Complete(SocialSource.Gitee));
        Assert.False(new SocialCredentials("a", "b").Complete(SocialSource.WeChatEnterprise));
        Assert.True(new SocialCredentials("a", "b", "1").Complete(SocialSource.WeChatEnterprise));
        Assert.False(new SocialCredentials("a", "b").Complete(SocialSource.Alipay));
        Assert.True(new SocialCredentials("a", "b", "", "k").Complete(SocialSource.Alipay));
    }

    [Fact]
    public void NewRequestErrors()
    {
        var good = new SocialCredentials("id", "s", "1", "k");
        foreach (var (type, cred, redirect, code, message) in new (int, SocialCredentials, string?, int, string)[]
                 {
                     (99, good, "https://example.com/cb", SocialAuthException.StatusFailure, "社交平台未开启"),
                     (20, new SocialCredentials("id", " "), null, SocialAuthException.StatusFailure, "社交平台未配置"),
                     (30, new SocialCredentials("id", "s"), null, SocialAuthException.StatusFailure, "社交平台未配置"),
                     (40, new SocialCredentials("id", "s"), null, SocialAuthException.StatusFailure, "社交平台未配置"),
                     (40, good, null, SocialAuthException.StatusFailure, "暂不支持支付宝小程序授权"),
                     (10, good, null, SocialAuthException.StatusIllegalRedirectUri, "Illegal redirect uri [GITEE]"),
                     (50, good, "ftp://x", SocialAuthException.StatusIllegalRedirectUri, "Illegal redirect uri [QQ]"),
                 })
        {
            var e = Assert.Throws<SocialAuthException>(() => SocialPlatformClient.NewRequest(type, cred, redirect));
            AssertAuthError(e, code, message);
        }
        foreach (var type in new[] { 20, 30, 31, 34 })
        {
            Assert.NotNull(SocialPlatformClient.NewRequest(type, good, null));
        }
        // 含密钥，ToString 不输出凭据
        Assert.Equal("SocialAuthRequest(DINGTALK_V2)", SocialPlatformClient.NewRequest(20, good, null).ToString());
        Assert.Equal("SocialCredentials(***)", good.ToString());
    }

    [Fact]
    public void Encoding()
    {
        Assert.Equal("a+b%26c%2F%E4%B8%AD*%7E-._", SocialPlatformClient.FormEncode("a b&c/中*~-._"));
        Assert.Equal("a%20b%2Ac%7E", SocialPlatformClient.JustAuthEncode("a b*c~"));
        Assert.Equal("/p?code=a+b%26c&k=%E4%B8%AD", SocialPlatformClient.Query("/p", [("code", "a b&c"), ("k", "中")]));
        Assert.Equal("https://a/b?x=1&y=", SocialPlatformClient.BuildUrl("https://a/b", [("x", "1"), ("y", "")]));
        Assert.Equal("https://a/b?x=1&scope=all", SocialPlatformClient.BuildUrl("https://a/b?x=1", [("scope", "all")]));
    }

    [Fact]
    public void PlatformError()
    {
        foreach (var (input, want) in new (string?, string)[]
                 {
                     ("40029", "社交平台返回错误（错误码 40029）"),
                     ("Forbidden.AccessDenied_x-1", "社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）"),
                     ("invalid code, hint: [abc]", "社交平台返回错误"),
                     ("错误", "社交平台返回错误"),
                     (new string('a', 65), "社交平台返回错误"),
                     ("", "社交平台返回错误"),
                     (new string('a', 64), "社交平台返回错误（错误码 " + new string('a', 64) + "）"),
                     (null, "社交平台返回错误"),
                 })
        {
            Assert.Equal(want, SocialPlatformClient.PlatformError(input));
        }
    }

    /// <summary>网络错误只输出固定分类，不带底层错误文本（地址、查询串里的密钥、平台可控的 Location 等）。</summary>
    [Fact]
    public void DescribeUsesFixedCategories()
    {
        Assert.Equal("超时", SocialPlatformClient.Describe(new TaskCanceledException("https://h/?secret=TOPSECRET")));
        Assert.Equal("连接被拒绝", SocialPlatformClient.Describe(new HttpRequestException(HttpRequestError.ConnectionError,
            "Connection refused (10.1.2.3:8443)", new SocketException((int)SocketError.ConnectionRefused))));
        Assert.Equal("网络错误（connect）", SocialPlatformClient.Describe(new HttpRequestException(HttpRequestError.ConnectionError,
            "10.1.2.3:8443")));
        Assert.Equal("域名解析失败", SocialPlatformClient.Describe(new HttpRequestException(HttpRequestError.NameResolutionError, "h")));
        Assert.Equal("连接被关闭", SocialPlatformClient.Describe(new IOException("reset by 127.0.0.1:2222")));
        Assert.Equal("请求失败", SocialPlatformClient.Describe(new HttpRequestException("failed to parse Location header \"LEAK\"")));
    }

    [Fact]
    public void RawUserInfoRemovesCredentialsRecursively()
    {
        Assert.True(SocialJson.TryParse("""
            {"accessToken":"a","refresh_token":"r","openId":"o","expireIn":7200,"nested":[{"session_key":"s","nick":"n"}],"code":"c",
            "corpId":"x","User_Ticket":"t","Secret":"z","mac_key":"m","idToken":"i"}
            """, out var value));
        Assert.Equal("""{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}""", SocialJson.RawUserInfoJson(value));
        Assert.True(((JsonObject)value!).ContainsKey("accessToken"));
        Assert.Equal("null", SocialJson.RawUserInfoJson(null));
    }

    [Fact]
    public void RawUserInfoKeepsNumbersAndNoHtmlEscape()
    {
        Assert.True(SocialJson.TryParse("""{"b":1.50,"a":"<x>&","big":12345678901234567890}""", out var value));
        Assert.Equal("""{"a":"<x>&","b":1.50,"big":12345678901234567890}""", SocialJson.RawUserInfoJson(value));
    }

    [Fact]
    public void OversizedJsonIsReplaced()
    {
        Assert.Equal("""{"truncated":true}""", SocialJson.RawUserInfoJson(new JsonObject { ["nick"] = new string('x', 2000) }));
        // 恰好 1024 个字符保留：{"k":"…"} 共 8 个固定字符
        var exact = new JsonObject { ["k"] = string.Concat(Enumerable.Repeat("中", SocialJson.RawInfoMaxChars - 8)) };
        Assert.DoesNotContain("truncated", SocialJson.RawUserInfoJson(exact), StringComparison.Ordinal);
        var over = new JsonObject { ["k"] = string.Concat(Enumerable.Repeat("中", SocialJson.RawInfoMaxChars - 7)) };
        Assert.Equal("""{"truncated":true}""", SocialJson.RawUserInfoJson(over));
        Assert.Equal("ab", SocialJson.FitColumn("ab"));
    }

    [Fact]
    public void ScrubJson()
    {
        Assert.Equal("""{"unionId":"u"}""", SocialJson.ScrubJson("""{"accessToken":"a","unionId":"u"}"""));
        Assert.Equal("null", SocialJson.ScrubJson("null"));
        foreach (var bad in new[] { """{"accessToken":"a",""", "", "{} x", null })
        {
            Assert.Null(SocialJson.ScrubJson(bad));
        }
    }

    [Fact]
    public void RawTokenJsonNullsCredentials()
    {
        var token = new SocialAuthToken
        {
            AccessToken = "a",
            RefreshToken = "r",
            IdToken = "i",
            AccessCode = "ac",
            Code = "c",
            OauthToken = "o",
            OauthTokenSecret = "os",
            MacKey = "mk",
            OpenId = "oid",
            Scope = "sc",
            ExpireIn = 5,
        };
        var got = SocialJson.RawTokenJson(token);
        foreach (var leak in new[] { "\"a\"", "\"r\"", "\"i\"", "\"ac\"", "\"c\"", "\"o\"", "\"os\"", "\"mk\"" })
        {
            Assert.DoesNotContain(leak, got, StringComparison.Ordinal);
        }
        Assert.StartsWith("""{"accessToken":null,"expireIn":5,"refreshToken":null,""", got, StringComparison.Ordinal);
        Assert.Contains("\"openId\":\"oid\"", got, StringComparison.Ordinal);
        Assert.Contains("\"scope\":\"sc\"", got, StringComparison.Ordinal);
        Assert.EndsWith("""
            "oauthCallbackConfirmed":null,"username":null,"corpId":null}
            """, got, StringComparison.Ordinal);
        Assert.Equal("a", token.AccessToken);
        Assert.Equal("""{"truncated":true}""", SocialJson.FitColumn(SocialJson.RawTokenJson(new SocialAuthToken { OpenId = new string('x', 2000) })));
    }

    [Fact]
    public void Getters()
    {
        Assert.True(SocialJson.TryParse("""{"a":1,"b":"2","c":3.9,"d":null,"e":true,"f":"x","g":{"k":"<v>"},"h":99999999999}""",
            out var value));
        var obj = (JsonObject)value!;
        Assert.Equal("1", SocialJson.GetString(obj, "a"));
        Assert.Null(SocialJson.GetString(obj, "d"));
        Assert.Null(SocialJson.GetString(obj, "missing"));
        Assert.Equal("true", SocialJson.GetString(obj, "e"));
        Assert.Equal("""{"k":"<v>"}""", SocialJson.GetString(obj, "g"));
        Assert.Equal(2, SocialJson.GetInt(obj, "b"));
        Assert.Equal(3, SocialJson.GetInt(obj, "c"));
        Assert.Equal(0, SocialJson.GetInt(obj, "missing"));
        Assert.Equal(0, SocialJson.GetInt(obj, "f"));
        Assert.Equal(1, SocialJson.GetInt(obj, "a"));
        Assert.Equal(unchecked((int)99999999999L), SocialJson.GetInt(obj, "h"));
    }

    [Fact]
    public void TryParseRejectsTrailingAndEmpty()
    {
        foreach (var bad in new[] { "", "{\"a\":1} x", "<html>", "{" })
        {
            Assert.False(SocialJson.TryParse(bad, out _), bad);
        }
        Assert.True(SocialJson.TryParse("[1]", out var array));
        Assert.IsType<JsonArray>(array);
    }
}
