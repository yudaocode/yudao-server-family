using System.Text;
using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>OAuth2.0 开放接口：授权页、四种授权类型、令牌校验与删除、按 scope 访问用户信息。</summary>
public class OAuth2OpenHttpTests(ServerFixture fixture)
{
    private const string Redirect = "https://it.example.com/cb?from=it";
    private const string Secret = "it-secret";

    private static readonly string[] GrantTypes = ["password", "authorization_code", "implicit", "client_credentials", "refresh_token"];
    private static readonly string[] ClientScopes = ["user.read", "user.write"];

    private async Task<string> CreateClientAsync(string admin, string[]? autoApprove = null)
    {
        var clientId = "it-open-" + AdminSeed.Tag();
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Post, "/system/oauth2-client/create", admin, new
        {
            clientId,
            secret = Secret,
            name = "开放接口客户端",
            logo = "https://it.example.com/logo.png",
            status = 0,
            accessTokenValiditySeconds = 1800,
            refreshTokenValiditySeconds = 43200,
            redirectUris = new[] { Redirect },
            authorizedGrantTypes = GrantTypes,
            scopes = ClientScopes,
            autoApproveScopes = autoApprove ?? [],
            additionalInformation = """{"site":"it"}""",
        }));
        return clientId;
    }

    /// <summary>以 Basic 请求头调用免登录接口，参数放表单。</summary>
    private async Task<JsonElement> OpenAsync(HttpMethod method, string path, string clientId, Dictionary<string, string> form, string secret = Secret,
        long tenantId = 1)
    {
        using var request = new HttpRequestMessage(method, "/admin-api/system/oauth2" + path);
        request.Headers.Add("tenant-id", tenantId.ToString(System.Globalization.CultureInfo.InvariantCulture));
        request.Headers.Add("Authorization", "Basic " + Convert.ToBase64String(Encoding.UTF8.GetBytes(clientId + ":" + secret)));
        if (method == HttpMethod.Post)
        {
            request.Content = new FormUrlEncodedContent(form);
        }
        else
        {
            request.RequestUri = new Uri(request.RequestUri + "?" + Query(form), UriKind.Relative);
        }
        using var response = await fixture.Client.SendAsync(request, Http.Ct);
        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync(Http.Ct));
        return document.RootElement.Clone();
    }

    private static string Query(Dictionary<string, string> form) =>
        string.Join('&', form.Select(pair => pair.Key + "=" + Uri.EscapeDataString(pair.Value)));

    private Task<JsonElement> ApproveAsync(string token, string clientId, string? scope, bool autoApprove, string responseType = "code", string? state = null)
    {
        var form = new Dictionary<string, string>
        {
            ["response_type"] = responseType,
            ["client_id"] = clientId,
            ["redirect_uri"] = Redirect,
            ["auto_approve"] = autoApprove ? "true" : "false",
        };
        if (scope is not null)
        {
            form["scope"] = scope;
        }
        if (state is not null)
        {
            form["state"] = state;
        }
        return AdminSeed.CallAsync(fixture, HttpMethod.Post, "/system/oauth2/authorize?" + Query(form), token);
    }

    private static string CodeOf(string redirect) => redirect.Split("code=")[1].Split('&')[0];

    /// <summary>库里有两行同编号的客户端时按系统异常（Java selectByClientId 是 selectOne），不任取一行签发。</summary>
    [Fact]
    public async Task DuplicatedClientIsSystemError()
    {
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var clientId = await CreateClientAsync(admin);
        var other = await CreateClientAsync(admin);
        var form = new Dictionary<string, string> { ["grant_type"] = "client_credentials", ["scope"] = "user.read" };
        Assert.Equal(1, await AdminSeed.ExecuteAsync(fixture, "UPDATE system_oauth2_client SET client_id = @clientId WHERE client_id = @other",
            new { clientId, other }));

        AdminSeed.AssertSystemError(await OpenAsync(HttpMethod.Post, "/token", clientId, form));

        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_oauth2_access_token WHERE client_id = @clientId",
            new { clientId }));
    }

    [Fact]
    public async Task AuthorizationCodeIsExchangedOnce()
    {
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var clientId = await CreateClientAsync(admin);

        var info = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/oauth2/authorize?clientId=" + clientId, admin));
        Assert.Equal("开放接口客户端", info.GetProperty("client").GetProperty("name").GetString());
        Assert.Equal(["user.read:False", "user.write:False"], Scopes(info));

        // 没有批准过，自动授权返回空地址；手动批准后只授予同意的 scope
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await ApproveAsync(admin, clientId, """{"user.read":true}""", true)).ValueKind);
        var redirect = Http.AssertSuccess(await ApproveAsync(admin, clientId, """{"user.read":true,"user.write":false}""", false, state: "a b")).GetString()!;
        Assert.StartsWith(Redirect + "&code=", redirect, StringComparison.Ordinal);
        Assert.EndsWith("&state=a%20b", redirect, StringComparison.Ordinal);
        info = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/oauth2/authorize?clientId=" + clientId, admin));
        Assert.Equal(["user.read:True", "user.write:False"], Scopes(info));

        // 授权码兑换后不能再用
        var form = new Dictionary<string, string> { ["grant_type"] = "authorization_code", ["code"] = CodeOf(redirect), ["redirect_uri"] = Redirect, ["state"] = "a b" };
        var token = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/token", clientId, form));
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form), 1_002_022_000, "code 不存在");
        Assert.Equal("bearer", token.GetProperty("token_type").GetString());
        Assert.Equal("user.read", token.GetProperty("scope").GetString());
        Assert.InRange(token.GetProperty("expires_in").GetInt64(), 1700, 1800);

        // 批准过之后可以自动授权
        redirect = Http.AssertSuccess(await ApproveAsync(admin, clientId, """{"user.read":true}""", true)).GetString()!;
        form["code"] = CodeOf(redirect);
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form), 1_002_021_002, "state 不匹配");
        // 核对失败的授权码已经消费
        form.Remove("state");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form), 1_002_022_000, "code 不存在");

        // 其它租户取不到授权码
        redirect = Http.AssertSuccess(await ApproveAsync(admin, clientId, null, false)).GetString()!;
        form["code"] = CodeOf(redirect);
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form, tenantId: tenantId), 1_002_022_000, "code 不存在");
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_oauth2_code SET expires_time = '2020-01-01 00:00:00' WHERE code = @code", new { code = form["code"] });
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form), 1_002_022_001, "code 已过期");
    }

    private static IEnumerable<string> Scopes(JsonElement info) =>
        info.GetProperty("scopes").EnumerateArray().Select(item => item.GetProperty("key").GetString() + ":" + item.GetProperty("value").GetBoolean());

    [Fact]
    public async Task ImplicitGrantAndDenialRedirect()
    {
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var clientId = await CreateClientAsync(admin, ["user.read"]);
        var redirect = Http.AssertSuccess(await ApproveAsync(admin, clientId, """{"user.read":true}""", true, "token", "s")).GetString()!;
        Assert.StartsWith(Redirect + "#access_token=", redirect, StringComparison.Ordinal);
        Assert.Contains("&token_type=bearer&state=s&expires_in=", redirect, StringComparison.Ordinal);
        Assert.EndsWith("&scope=user.read&site=it", redirect, StringComparison.Ordinal);
        // 自动授权也要留下批准记录
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_oauth2_approve WHERE client_id = @clientId AND scope = 'user.read' AND approved = b'1' AND tenant_id = 1", new { clientId }));

        Assert.Equal(Redirect + "#error=access_denied&error_description=User%20denied%20access",
            Http.AssertSuccess(await ApproveAsync(admin, clientId, """{"user.read":false}""", false, "token")).GetString());
        Http.AssertError(await ApproveAsync(admin, clientId, null, false, "other"), 400, "response_type 参数值只允许 code 和 token");
        Http.AssertError(await ApproveAsync(admin, clientId, """{"other":true}""", false), 1_002_020_004, "授权范围过大");
        AdminSeed.AssertSystemError(await ApproveAsync(admin, clientId, """{"user.read":"yes"}""", false));
    }

    [Fact]
    public async Task TokenGrantsCheckTheClient()
    {
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var clientId = await CreateClientAsync(admin);
        var form = new Dictionary<string, string> { ["grant_type"] = "password", ["username"] = "admin", ["password"] = "admin123", ["scope"] = "user.read" };

        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, form, "wrong"), 1_002_020_006, "无效 client_secret: {}");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, new(form) { ["scope"] = "user.read other" }), 1_002_020_004, "授权范围过大");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, new(form) { ["redirect_uri"] = Redirect + "&x=1" }), 1_002_020_005,
            "无效 redirect_uri: " + Redirect + "&x=1");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, new(form) { ["grant_type"] = "implicit" }), 400, "Token 接口不支持 implicit 授权模式");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, new(form) { ["grant_type"] = "x" }), 400, "未知授权类型(x)");
        Http.AssertError(await Http.PostAsync(fixture.Client, "/admin-api/system/oauth2/token?grant_type=password"), 400, "client_id 或 client_secret 未正确传递");
        // 授权类型与客户端凭据都不对时，先报授权类型
        Http.AssertError(await Http.PostAsync(fixture.Client, "/admin-api/system/oauth2/token?grant_type=x"), 400, "未知授权类型(x)");
        Http.AssertError(await Http.PostAsync(fixture.Client, "/admin-api/system/oauth2/token?grant_type=implicit"), 400, "Token 接口不支持 implicit 授权模式");
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/token", clientId, new(form) { ["password"] = "wrong" }), 1_002_000_000, "登录失败，账号密码不正确");

        // 客户端凭据也可以放参数里
        var password = Http.AssertSuccess(await Http.PostAsync(fixture.Client,
            $"/admin-api/system/oauth2/token?client_id={clientId}&client_secret={Secret}&{Query(form)}"));
        var access = password.GetProperty("access_token").GetString()!;
        var refreshed = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/token", clientId,
            new() { ["grant_type"] = "refresh_token", ["refresh_token"] = password.GetProperty("refresh_token").GetString()! }));
        Assert.Equal("user.read", refreshed.GetProperty("scope").GetString());

        var check = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/check-token", clientId, new() { ["token"] = access }));
        Assert.Equal((1, 2, 1, clientId), (check.GetProperty("user_id").GetInt64(), check.GetProperty("user_type").GetInt32(),
            check.GetProperty("tenant_id").GetInt64(), check.GetProperty("client_id").GetString()));
        Assert.InRange(check.GetProperty("exp").GetInt64() - DateTimeOffset.UtcNow.ToUnixTimeSeconds(), 1700, 1800);

        // 其它租户、其它客户端不能删除；删除后校验报未登录
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        Assert.False(Http.AssertSuccess(await OpenAsync(HttpMethod.Delete, "/token", clientId, new() { ["token"] = access }, tenantId: tenantId)).GetBoolean());
        Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/check-token", clientId, new() { ["token"] = access }));
        var other = await CreateClientAsync(admin);
        Assert.False(Http.AssertSuccess(await OpenAsync(HttpMethod.Delete, "/token", other, new() { ["token"] = access })).GetBoolean());
        Assert.True(Http.AssertSuccess(await OpenAsync(HttpMethod.Delete, "/token", clientId, new() { ["token"] = access })).GetBoolean());
        Http.AssertError(await OpenAsync(HttpMethod.Post, "/check-token", clientId, new() { ["token"] = access }), 401, "访问令牌不存在");
    }

    [Fact]
    public async Task ScopeGuardsUserEndpoints()
    {
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var clientId = await CreateClientAsync(admin);
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var deptId = await AdminSeed.CreateDeptAsync(fixture, tenantId, "开放接口部门");
        var (userId, _, login) = await AdminSeed.GrantedUserAsync(fixture, tenantId, [], deptId: deptId);
        var username = await AdminSeed.ScalarTextAsync(fixture, "SELECT username FROM system_users WHERE id = @userId", new { userId });

        // 普通登录的令牌没有 scope
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/oauth2/user/get", login, tenantId: tenantId), 403, "没有该操作权限");
        var token = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/token", clientId,
            new() { ["grant_type"] = "password", ["username"] = username, ["password"] = AdminSeed.Password, ["scope"] = "user.read" }, tenantId: tenantId))
            .GetProperty("access_token").GetString()!;
        var user = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/oauth2/user/get", token, tenantId: tenantId));
        Assert.Equal((userId, username, "开放接口部门"), (AdminSeed.AssertJavaLong(user.GetProperty("id")), user.GetProperty("username").GetString(),
            user.GetProperty("dept").GetProperty("name").GetString()));
        Assert.Equal(JsonValueKind.Null, user.GetProperty("posts").ValueKind);
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, "/system/oauth2/user/update", token, new { nickname = "x" }, tenantId), 403, "没有该操作权限");

        token = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/token", clientId,
            new() { ["grant_type"] = "password", ["username"] = username, ["password"] = AdminSeed.Password, ["scope"] = "user.write" }, tenantId: tenantId))
            .GetProperty("access_token").GetString()!;
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Put, "/system/oauth2/user/update", token, new { nickname = "新昵称" }, tenantId));
        Assert.Equal("新昵称", await AdminSeed.ScalarTextAsync(fixture, "SELECT nickname FROM system_users WHERE id = @userId", new { userId }));

        // 客户端模式没有对应用户
        var client = Http.AssertSuccess(await OpenAsync(HttpMethod.Post, "/token", clientId,
            new() { ["grant_type"] = "client_credentials", ["scope"] = "user.read" }, tenantId: tenantId)).GetProperty("access_token").GetString()!;
        AdminSeed.AssertSystemError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/oauth2/user/get", client, tenantId: tenantId));
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/system/user/page", client, tenantId: tenantId), 403, "没有该操作权限");
    }
}
