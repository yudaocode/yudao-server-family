using System.Text.Json;
using StackExchange.Redis;
using Xunit;
using Yudao.Module.System.Social.Provider;

namespace Yudao.IntegrationTests;

/// <summary>
/// 社交客户端管理、授权跳转地址与 state 存储的 HTTP 契约（不请求真实社交平台；换码、登录与绑定在 E2E 用本机钉钉替身验证）。
/// 断言来源（Java 9be291b8）：SocialClientController、SocialClientServiceImpl、SocialClientSaveReqVO、AuthController#socialLogin，
/// 与 Go social 的差异处理一致（state 绑定租户、用户类型、平台与社交客户端）。
/// </summary>
public sealed class SocialHttpTests(ServerFixture fixture)
{
    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, url, token, json);

    private Task<int> CleanupAsync(params int[] socialTypes) =>
        AdminSeed.ExecuteAsync(fixture, "DELETE FROM system_social_client WHERE tenant_id = 1 AND social_type IN ("
            + string.Join(",", socialTypes.Select(type => type.ToString(System.Globalization.CultureInfo.InvariantCulture))) + ")");

    [Fact]
    public async Task RedisStateStoreCompareAndDelete()
    {
        var store = new RedisSocialStateStore(fixture.Redis);
        var db = fixture.Redis.GetDatabase();
        var (state, binding) = ("it-social-state-" + AdminSeed.Tag(), "1:2:20:7");
        var key = RedisSocialStateStore.KeyPrefix + state;
        try
        {
            await store.SaveAsync(state, binding);
            var ttl = await db.KeyTimeToLiveAsync(key);
            Assert.InRange(ttl!.Value, TimeSpan.FromHours(23), TimeSpan.FromHours(24));
            // 上下文不符：不通过也不消耗
            foreach (var other in new[] { "9:2:20:7", "1:3:20:7", "1:2:30:7", "1:2:20:8", "" })
            {
                Assert.False(await store.ConsumeAsync(state, other));
            }
            Assert.True(await db.KeyExistsAsync(key));
            // 一致：通过并删除，只能用一次
            Assert.True(await store.ConsumeAsync(state, binding));
            Assert.False(await store.ConsumeAsync(state, binding));
            Assert.False(await db.KeyExistsAsync(key));
            Assert.False(await store.ConsumeAsync("it-social-missing-" + AdminSeed.Tag(), binding));

            // 并发消费只有一次通过
            await store.SaveAsync(state, binding);
            var results = await Task.WhenAll(Enumerable.Range(0, 16).Select(_ => Task.Run(() => store.ConsumeAsync(state, binding))));
            Assert.Equal(1, results.Count(ok => ok));
        }
        finally
        {
            await db.KeyDeleteAsync(key);
        }
    }

    [Fact]
    public async Task SocialClientAdmin()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        await CleanupAsync(30, 40, 50);
        try
        {
            // 校验：企业微信要 agentId，支付宝小程序要 publicKey，类型取值范围
            object Body(int socialType, string? agentId = null, string? publicKey = null, long? id = null, string name = "it-social") => new
            {
                id,
                name,
                socialType,
                userType = 2,
                clientId = "cid-" + socialType,
                clientSecret = "secret-" + socialType,
                agentId,
                publicKey,
                status = 0,
            };
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/social-client/create", token, Body(30)), "agentId 不能为空");
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/social-client/create", token, Body(40)), "publicKey 不能为空");
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/social-client/create", token, Body(99)),
                "必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]");

            var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/social-client/create", token, Body(30, "1000"))).GetInt64();
            // 同租户、同用户类型、同平台只能有一个
            Http.AssertError(await CallAsync(HttpMethod.Post, "/system/social-client/create", token, Body(30, "1001")), 1_002_018_211, "社交客户端已存在配置");

            var detail = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/social-client/get?id={id}", token));
            Assert.Equal(["agentId", "clientId", "clientSecret", "createTime", "id", "name", "publicKey", "socialType", "status", "userType"],
                detail.EnumerateObject().Select(p => p.Name).Order(StringComparer.Ordinal).ToArray());
            Assert.Equal("secret-30", detail.GetProperty("clientSecret").GetString());
            Assert.Equal("1000", detail.GetProperty("agentId").GetString());
            Assert.Equal(JsonValueKind.Null, detail.GetProperty("publicKey").ValueKind);

            // 修改：只写非 null 的 agentId、publicKey
            Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/social-client/update", token, new
            {
                id,
                name = "it-social-2",
                socialType = 30,
                userType = 2,
                clientId = "cid-30",
                clientSecret = "secret-30b",
                agentId = "1002",
                publicKey = (string?)null,
                status = 1,
            }));
            detail = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/social-client/get?id={id}", token));
            Assert.Equal("it-social-2", detail.GetProperty("name").GetString());
            Assert.Equal("1002", detail.GetProperty("agentId").GetString());
            Assert.Equal(1, detail.GetProperty("status").GetInt32());
            Assert.Equal("secret-30b", detail.GetProperty("clientSecret").GetString());
            Http.AssertError(await CallAsync(HttpMethod.Put, "/system/social-client/update", token, Body(50, id: id + 100000)),
                1_002_018_210, "社交客户端不存在");

            var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/social-client/page?pageNo=1&pageSize=10&name=it-social&socialType=30",
                token));
            Assert.Equal(1, page.GetProperty("total").GetInt64());
            Assert.Equal(id, page.GetProperty("list")[0].GetProperty("id").GetInt64());

            Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/social-client/delete?id={id}", token));
            Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/social-client/delete?id={id}", token), 1_002_018_210, "社交客户端不存在");
            Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/social-client/get?id={id}", token)).ValueKind);
        }
        finally
        {
            await CleanupAsync(30, 40, 50);
        }
    }

    /// <summary>授权跳转地址：state 写入 Redis，绑定「租户:用户类型:平台:社交客户端」；未配置、禁用与小程序的报错。</summary>
    [Fact]
    public async Task SocialAuthRedirect()
    {
        await CleanupAsync(10, 34);
        try
        {
            async Task<JsonElement> RedirectAsync(int type) =>
                await Http.GetAsync(fixture.Client, $"/admin-api/system/auth/social-auth-redirect?type={type}&redirectUri=https%3A%2F%2Fexample.com%2Fcb");
            Http.AssertError(await RedirectAsync(10), 1_002_018_000, "社交授权失败，原因是：社交平台未配置");
            Http.AssertError(await RedirectAsync(99), 1_002_018_000, "社交授权失败，原因是：社交平台未开启");

            var giteeId = await AdminSeed.InsertAsync(fixture,
                "INSERT INTO system_social_client (name, social_type, user_type, client_id, client_secret, status, tenant_id) " +
                "VALUES ('it-gitee', 10, 2, 'app 1', 'sec', 0, 1)");
            var url = Http.AssertSuccess(await RedirectAsync(10)).GetString()!;
            Assert.StartsWith("https://gitee.com/oauth/authorize?response_type=code&client_id=app+1&redirect_uri=https://example.com/cb&state=", url,
                StringComparison.Ordinal);
            Assert.EndsWith("&scope=user_info", url, StringComparison.Ordinal);
            var state = url.Split("&state=")[1].Split('&')[0];
            Assert.Matches("^[0-9a-f]{32}$", state);
            var key = RedisSocialStateStore.KeyPrefix + state;
            Assert.Equal($"1:2:10:{giteeId}", (string?)await fixture.Redis.GetDatabase().StringGetAsync(key));
            await fixture.Redis.GetDatabase().KeyDeleteAsync(key);

            // 禁用后按未配置处理
            await AdminSeed.ExecuteAsync(fixture, "UPDATE system_social_client SET status = 1 WHERE id = @giteeId", new { giteeId });
            Http.AssertError(await RedirectAsync(10), 1_002_018_000, "社交授权失败，原因是：社交平台未配置");

            // 小程序没有授权地址：系统异常
            await AdminSeed.InsertAsync(fixture,
                "INSERT INTO system_social_client (name, social_type, user_type, client_id, client_secret, status, tenant_id) " +
                "VALUES ('it-mini', 34, 2, 'wx', 'sec', 0, 1)");
            AdminSeed.AssertSystemError(await RedirectAsync(34));

            // type、redirectUri 必填
            var missing = await Http.GetAsync(fixture.Client, "/admin-api/system/auth/social-auth-redirect?type=10");
            Assert.Equal(400, missing.GetProperty("code").GetInt32());
        }
        finally
        {
            await CleanupAsync(10, 34);
        }
    }

    /// <summary>同一 type + openid 有多行时解绑不报错（Java selectFirstOne），删除本人在该平台的绑定，社交用户都保留。</summary>
    [Fact]
    public async Task UnbindWithDuplicateSocialUsers()
    {
        var (userId, _, token) = await AdminSeed.GrantedUserAsync(fixture, 1, ["system:post:query"]);
        var openid = "it-openid-" + AdminSeed.Tag();
        var socialUserId = 0L;
        for (var i = 0; i < 2; i++)
        {
            socialUserId = await AdminSeed.InsertAsync(fixture,
                "INSERT INTO system_social_user (type, openid, raw_token_info, nickname, raw_user_info, code, tenant_id) VALUES (20, @openid, '{}', 'it', '{}', '', 1)",
                new { openid });
        }
        await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_social_user_bind (user_id, user_type, social_type, social_user_id, tenant_id) VALUES (@userId, 2, 20, @socialUserId, 1)",
            new { userId, socialUserId });

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/social-user/unbind", token, new { type = 20, openid })).GetBoolean());
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_social_user_bind WHERE user_id = @userId AND deleted = b'0'",
            new { userId }));
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_social_user WHERE openid = @openid AND deleted = b'0'",
            new { openid }));
    }

    /// <summary>社交快捷登录与绑定的参数校验在请求平台之前（授权码、state 长度上限 256 个字符）。</summary>
    [Fact]
    public async Task SocialLoginValidation()
    {
        AdminSeed.AssertInvalid(await Http.PostAsync(fixture.Client, "/admin-api/system/auth/social-login", new { type = 20, code = "", state = "s" }),
            "授权码不能为空");
        AdminSeed.AssertInvalid(await Http.PostAsync(fixture.Client, "/admin-api/system/auth/social-login",
            new { type = 20, code = new string('a', 257), state = "s" }), "授权码长度不能超过 256 个字符");
        AdminSeed.AssertInvalid(await Http.PostAsync(fixture.Client, "/admin-api/system/auth/social-login",
            new { type = 20, code = "c", state = new string('a', 257) }), "state 长度不能超过 256 个字符");
        var token = await AdminSeed.AdminTokenAsync(fixture);
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/social-user/bind", token, new { type = 20, code = "c", state = "" }),
            "state 不能为空");
        // 解绑参数没有 @Valid：找不到社交用户
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/social-user/unbind", token, new { type = 20 }), 1_002_018_001,
            "社交授权失败，找不到对应的用户");
        Assert.Equal(JsonValueKind.Array, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/social-user/get-bind-list", token)).ValueKind);
    }
}
