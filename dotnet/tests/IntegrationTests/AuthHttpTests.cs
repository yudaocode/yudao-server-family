using System.Globalization;
using System.Text.Json;
using Xunit;
using Yudao.Framework.Captcha;

namespace Yudao.IntegrationTests;

/// <summary>
/// 登录纵切的 HTTP 契约：租户、登录、权限信息、刷新、登出、验证码，以及鉴权、租户校验和参数校验的拒绝响应。
/// </summary>
public sealed class AuthHttpTests(ServerFixture fixture)
{
    private const string Login = "/admin-api/system/auth/login";
    private const string PermissionInfo = "/admin-api/system/auth/get-permission-info";
    private const string Refresh = "/admin-api/system/auth/refresh-token";
    private const string Logout = "/admin-api/system/auth/logout";

    private HttpClient Client => fixture.Client;

    private async Task<long> CountAsync(string sql, object parameters) =>
        await fixture.Db.Create().Ado.GetLongAsync(fixture.Sql(sql), parameters);

    [Fact]
    public async Task TenantLookupByName()
    {
        var found = Http.AssertSuccess(await Http.GetAsync(Client,
            "/admin-api/system/tenant/get-id-by-name?name=" + Uri.EscapeDataString("芋道源码"), tenantId: null));
        var missing = Http.AssertSuccess(await Http.GetAsync(Client,
            "/admin-api/system/tenant/get-id-by-name?name=" + Uri.EscapeDataString("不存在的租户"), tenantId: null));
        var noParam = await Http.GetAsync(Client, "/admin-api/system/tenant/get-id-by-name", tenantId: null);

        Assert.Equal(1, found.GetInt64());
        Assert.Equal(JsonValueKind.Null, missing.ValueKind);
        Http.AssertError(noParam, 400, "请求参数缺失:name");
    }

    [Fact]
    public async Task TenantSimpleListAndWebsite()
    {
        var list = Http.AssertSuccess(await Http.GetAsync(Client, "/admin-api/system/tenant/simple-list", tenantId: null));
        var first = list.EnumerateArray().First(item => item.GetProperty("id").GetInt64() == 1);
        Assert.Equal("芋道源码", first.GetProperty("name").GetString());
        Assert.Equal(JsonValueKind.Null, first.GetProperty("contactName").ValueKind);

        var byWebsite = Http.AssertSuccess(await Http.GetAsync(Client,
            "/admin-api/system/tenant/get-by-website?website=www.iocoder.cn", tenantId: null));
        Assert.Equal(1, byWebsite.GetProperty("id").GetInt64());

        var badWebsite = await Http.GetAsync(Client, "/admin-api/system/tenant/get-by-website?website=a%2Fb", tenantId: null);
        Http.AssertError(badWebsite, 400, "请求参数不正确:网站域名格式不正确");
    }

    [Fact]
    public async Task LoginIssuesTokensCachesAndLogs()
    {
        var logsBefore = await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE username = @u AND result = 0 AND log_type = 100 AND tenant_id = 1", new { u = "admin" });

        var (userId, accessToken, refreshToken, expiresTime) = await Http.LoginAsync(Client);

        Assert.Equal(1, userId);
        Assert.Matches("^[0-9a-f]{32}$", accessToken);
        Assert.Matches("^[0-9a-f]{32}$", refreshToken);
        var remaining = expiresTime - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        Assert.InRange(remaining, 1_700_000L, 1_810_000L); // 默认客户端 access_token_validity_seconds = 1800

        Assert.Equal(1, await CountAsync(
            "SELECT COUNT(*) FROM system_oauth2_access_token WHERE access_token = @t AND user_id = 1 AND user_type = 2 AND tenant_id = 1 AND deleted = b'0'",
            new { t = accessToken }));
        Assert.Equal(1, await CountAsync(
            "SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE refresh_token = @t AND tenant_id = 1 AND deleted = b'0'",
            new { t = refreshToken }));
        Assert.Equal(logsBefore + 1, await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE username = @u AND result = 0 AND log_type = 100 AND tenant_id = 1", new { u = "admin" }));

        var cached = await fixture.Redis.GetDatabase().StringGetAsync("oauth2_access_token:" + accessToken);
        Assert.False(cached.IsNull);
        using var json = JsonDocument.Parse(cached.ToString());
        Assert.Equal(accessToken, json.RootElement.GetProperty("accessToken").GetString());
        Assert.Equal(1, json.RootElement.GetProperty("tenantId").GetInt64());
        var ttl = await fixture.Redis.GetDatabase().KeyTimeToLiveAsync("oauth2_access_token:" + accessToken);
        Assert.NotNull(ttl);
        Assert.InRange(ttl.Value.TotalSeconds, 1_700, 1_800);
    }

    [Fact]
    public async Task LoginRejections()
    {
        var failedBefore = await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE username = @u AND result = 10", new { u = "admin" });

        Http.AssertError(await Http.PostAsync(Client, Login, new { username = "admin", password = "wrong-password" }),
            1_002_000_000, "登录失败，账号密码不正确");
        Assert.Equal(failedBefore + 1, await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE username = @u AND result = 10", new { u = "admin" }));

        // 第一个失败的字段按声明顺序：username 在 password 之前
        Http.AssertError(await Http.PostAsync(Client, Login, new { username = "a", password = "x" }),
            400, "请求参数不正确:账号长度为 4-30 位");
        Http.AssertError(await Http.PostAsync(Client, Login, new { username = "admin" }),
            400, "请求参数不正确:密码不能为空");
        Http.AssertError(await Http.PostAsync(Client, Login, new { username = "ad min", password = "admin123" }),
            400, "请求参数不正确:账号格式为数字以及字母");
        Http.AssertError(await Http.PostAsync(Client, Login, """{"username":["admin"],"password":"admin123"}"""),
            400, "请求参数类型错误:username");
        Http.AssertError(await Http.PostAsync(Client, Login, """{"username":"admin","password":"admin123","socialType":99,"socialCode":"c","socialState":"s"}"""),
            400, "请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]");
        Http.AssertError(await Http.PostAsync(Client, Login, """{"username":"admin","password":"admin123","socialType":10,"socialState":"s"}"""),
            400, "请求参数不正确:授权码不能为空");
        Http.AssertError(await Http.PostAsync(Client, Login, "{\"username\":1"), 500, "系统异常");
    }

    [Fact]
    public async Task TenantHeaderIsValidated()
    {
        var body = new { username = "test", password = "admin123" };

        Http.AssertError(await Http.PostAsync(Client, Login, body, tenantId: null), 400, "请求的租户标识未传递，请进行排查");
        Http.AssertError(await Http.PostAsync(Client, Login, body, tenantId: 999_999), 1_002_015_000, "租户不存在");
        // 租户 121 的过期时间是 2026-07-10
        Http.AssertError(await Http.PostAsync(Client, Login, body, tenantId: 121), 1_002_015_002, "名字为【小租户】的租户已过期");
    }

    [Fact]
    public async Task PermissionInfoRequiresOwnTenantToken()
    {
        var (_, accessToken, _, _) = await Http.LoginAsync(Client);

        var data = Http.AssertSuccess(await Http.GetAsync(Client, PermissionInfo, token: accessToken));
        Assert.Equal(1, data.GetProperty("user").GetProperty("id").GetInt64());
        Assert.Equal("芋道源码", data.GetProperty("user").GetProperty("nickname").GetString());
        Assert.Contains("super_admin", data.GetProperty("roles").EnumerateArray().Select(item => item.GetString()));
        Assert.Contains("system:user:list", data.GetProperty("permissions").EnumerateArray().Select(item => item.GetString()));
        var menus = data.GetProperty("menus");
        Assert.True(menus.GetArrayLength() > 0);
        Assert.Equal(0, menus[0].GetProperty("parentId").GetInt64());

        var viaParam = Http.AssertSuccess(await Http.GetAsync(Client, PermissionInfo + "?token=" + accessToken));
        Assert.Equal(1, viaParam.GetProperty("user").GetProperty("id").GetInt64());

        Http.AssertError(await Http.GetAsync(Client, PermissionInfo), 401, "账号未登录");
        Http.AssertError(await Http.GetAsync(Client, PermissionInfo, token: "not-a-token"), 401, "账号未登录");
        Http.AssertError(await Http.GetAsync(Client, PermissionInfo, tenantId: 121, token: accessToken), 403, "您无权访问该租户的数据");
    }

    [Fact]
    public async Task UnmatchedRoutesAfterAuthentication()
    {
        var (_, accessToken, _, _) = await Http.LoginAsync(Client);

        Http.AssertError(await Http.GetAsync(Client, "/admin-api/system/not-exists"), 401, "账号未登录");
        Http.AssertError(await Http.GetAsync(Client, "/admin-api/system/not-exists", token: accessToken),
            404, "请求地址不存在:admin-api/system/not-exists");
        Http.AssertError(await Http.SendAsync(Client, HttpMethod.Delete, Login, token: accessToken),
            405, "请求方法不正确:Request method 'DELETE' is not supported");
    }

    [Fact]
    public async Task RefreshKeepsOldAccessTokenAndLogoutRemovesAll()
    {
        var (_, accessToken, refreshToken, _) = await Http.LoginAsync(Client);

        var refreshed = Http.AssertSuccess(await Http.PostAsync(Client, Refresh + "?refreshToken=" + refreshToken));
        var newAccessToken = refreshed.GetProperty("accessToken").GetString()!;
        Assert.NotEqual(accessToken, newAccessToken);
        Assert.Equal(refreshToken, refreshed.GetProperty("refreshToken").GetString());

        // Java 刷新时不删除旧访问令牌（多标签页共享刷新令牌），两者都可用
        Http.AssertSuccess(await Http.GetAsync(Client, PermissionInfo, token: accessToken));
        Http.AssertSuccess(await Http.GetAsync(Client, PermissionInfo, token: newAccessToken));

        Http.AssertError(await Http.PostAsync(Client, Refresh), 400, "请求参数缺失:refreshToken");
        Http.AssertError(await Http.PostAsync(Client, Refresh + "?refreshToken=missing-token"), 400, "无效的刷新令牌");

        Assert.True(Http.AssertSuccess(await Http.PostAsync(Client, Logout, token: newAccessToken)).GetBoolean());

        // 登出删除同一刷新令牌下的全部访问令牌、刷新令牌和缓存
        Http.AssertError(await Http.GetAsync(Client, PermissionInfo, token: newAccessToken), 401, "账号未登录");
        Http.AssertError(await Http.GetAsync(Client, PermissionInfo, token: accessToken), 401, "账号未登录");
        Assert.False(await fixture.Redis.GetDatabase().KeyExistsAsync("oauth2_access_token:" + accessToken));
        Assert.False(await fixture.Redis.GetDatabase().KeyExistsAsync("oauth2_access_token:" + newAccessToken));
        Assert.Equal(0, await CountAsync(
            "SELECT COUNT(*) FROM system_oauth2_access_token WHERE refresh_token = @t AND deleted = b'0'", new { t = refreshToken }));
        Http.AssertError(await Http.PostAsync(Client, Refresh + "?refreshToken=" + refreshToken), 400, "无效的刷新令牌");

        // 没有令牌的登出照常成功
        Assert.True(Http.AssertSuccess(await Http.PostAsync(Client, Logout)).GetBoolean());
    }

    /// <summary>用户行已删除、令牌还在时登出：照常删除令牌并记登出日志，账号为空（Java 的 username 没有非空约束）。</summary>
    [Fact]
    public async Task LogoutOfDeletedUserRemovesTokensAndLogs()
    {
        var (userId, _, token) = await AdminSeed.GrantedUserAsync(fixture, 1, []);
        // 只改用户行：删除接口会同时吊销令牌
        Assert.Equal(1, await AdminSeed.ExecuteAsync(fixture, "UPDATE system_users SET deleted = b'1' WHERE id = @userId", new { userId }));

        Assert.True(Http.AssertSuccess(await Http.PostAsync(Client, Logout, token: token)).GetBoolean());

        Assert.Equal(0, await CountAsync("SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = @userId AND deleted = b'0'", new { userId }));
        Assert.Equal(0, await CountAsync("SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = @userId AND deleted = b'0'", new { userId }));
        Assert.Equal(1, await CountAsync(
            "SELECT COUNT(*) FROM system_login_log WHERE user_id = @userId AND log_type = 200 AND result = 0 AND username = ''", new { userId }));
    }

    [Fact]
    public async Task CaptchaRequiredWhenEnabled()
    {
        var client = fixture.CaptchaClient;

        Http.AssertError(await Http.PostAsync(client, Login, new { username = "admin", password = "admin123" }),
            400, "请求参数不正确:验证码不能为空");
        var bad = await Http.PostAsync(client, Login, new { username = "admin", password = "admin123", captchaVerification = "bogus" });
        Assert.Equal(1_002_000_004, bad.GetProperty("code").GetInt32());
        Assert.StartsWith("验证码不正确，原因：", bad.GetProperty("msg").GetString(), StringComparison.Ordinal);
        // 空白票据不是空串：同 Java 查票据后按失效处理，并记验证码错误的登录日志
        const string CaptchaErrorLogs = "SELECT COUNT(*) FROM system_login_log WHERE username = 'admin' AND result = 31";
        var logsBefore = await CountAsync(CaptchaErrorLogs, new { });
        Http.AssertError(await Http.PostAsync(client, Login, new { username = "admin", password = "admin123", captchaVerification = "  " }),
            1_002_000_004, "验证码不正确，原因：验证码已失效，请重新获取");
        Assert.Equal(logsBefore + 1, await CountAsync(CaptchaErrorLogs, new { }));

        // 读取 Redis 里本轮验证码的答案，按前端的方式加密坐标，走完 get → check → login
        var got = await Http.PostAsync(client, "/admin-api/system/captcha/get", new { captchaType = "blockPuzzle" }, tenantId: null);
        Assert.Equal("0000", got.GetProperty("repCode").GetString());
        var captchaToken = got.GetProperty("repData").GetProperty("token").GetString()!;
        var stored = await fixture.Redis.GetDatabase().StringGetAsync("RUNNING:CAPTCHA:" + captchaToken);
        Assert.False(stored.IsNull);
        using var point = JsonDocument.Parse(stored.ToString());
        var secretKey = point.RootElement.GetProperty("secretKey").GetString()!;
        var x = point.RootElement.GetProperty("x").GetInt32();
        var y = point.RootElement.GetProperty("y").GetInt32();
        var plain = string.Create(CultureInfo.InvariantCulture, $$"""{"x":{{x}},"y":{{y}}}""");

        var check = await Http.PostAsync(client, "/admin-api/system/captcha/check", new
        {
            captchaType = "blockPuzzle",
            token = captchaToken,
            pointJson = CaptchaCodec.Encrypt(plain, secretKey),
        }, tenantId: null);
        Assert.Equal("0000", check.GetProperty("repCode").GetString());
        Assert.True(check.GetProperty("success").GetBoolean());

        var verification = CaptchaCodec.Encrypt(captchaToken + "---" + plain, secretKey);
        var login = Http.AssertSuccess(await Http.PostAsync(client, Login,
            new { username = "admin", password = "admin123", captchaVerification = verification }));
        Assert.Equal(1, login.GetProperty("userId").GetInt64());

        // 二次校验票据只能用一次
        var reused = await Http.PostAsync(client, Login, new { username = "admin", password = "admin123", captchaVerification = verification });
        Assert.Equal(1_002_000_004, reused.GetProperty("code").GetInt32());
    }

    [Fact]
    public async Task CaptchaCheckRejectsWrongPoint()
    {
        var got = await Http.PostAsync(Client, "/admin-api/system/captcha/get", new { captchaType = "blockPuzzle" }, tenantId: null);
        var captchaToken = got.GetProperty("repData").GetProperty("token").GetString()!;
        var secretKey = got.GetProperty("repData").GetProperty("secretKey").GetString()!;

        var check = await Http.PostAsync(Client, "/admin-api/system/captcha/check", new
        {
            captchaType = "blockPuzzle",
            token = captchaToken,
            pointJson = CaptchaCodec.Encrypt("""{"x":-100,"y":5}""", secretKey),
        }, tenantId: null);

        Assert.NotEqual("0000", check.GetProperty("repCode").GetString());
        Assert.False(check.GetProperty("success").GetBoolean());
        // 校验失败后该 token 作废
        Assert.False(await fixture.Redis.GetDatabase().KeyExistsAsync("RUNNING:CAPTCHA:" + captchaToken));
    }
}
