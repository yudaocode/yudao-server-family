using System.Net;
using System.Text;
using System.Text.Json;
using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Module.System.OAuth2;

namespace Yudao.IntegrationTests;

/// <summary>
/// 安全判定与实际端点一致、错误响应保留跨域头、盒装数值的空串语义。
/// 断言来源（Java 9be291b8）：TokenAuthenticationFilter#buildLoginUserByToken（用户类型不符抛 AccessDeniedException，
/// 由 GlobalExceptionHandler 返回 403「没有该操作权限」）、WebFrameworkUtils#getLoginUserType（按请求路径前缀，区分大小写）、
/// Spring MVC 路径匹配区分大小写且不匹配多余的结尾斜杠（未匹配返回 404「请求地址不存在:」）、
/// YudaoWebAutoConfiguration#corsFilterBean（CorsFilter 在过滤器链最前，错误响应同样带跨域头）、
/// Jackson 对盒装 Integer 的空串与 "null" 字符串取 null。
/// </summary>
public sealed class SecurityHttpTests(ServerFixture fixture)
{
    private const string PermissionInfo = "/admin-api/system/auth/get-permission-info";
    private const string Login = "/admin-api/system/auth/login";
    private const string Origin = "http://localhost:3000";

    private static CancellationToken Ct => Http.Ct;

    private async Task<string> MemberTokenAsync()
    {
        // 会员令牌只用于验证管理端拒绝：Java 的会员登录在 member 模块，这里经令牌服务直接签发
        var tokens = fixture.Services.GetRequiredService<OAuth2TokenService>();
        var created = await tokens.CreateAccessTokenAsync(TenantScope.Of(1), 1, UserType.Member, "default", null);
        return created.AccessToken;
    }

    private async Task<(JsonElement Body, HttpResponseMessage Response)> SendRawAsync(HttpMethod method, string url,
        string? json = null, string? token = null, string? origin = null, long? tenantId = 1)
    {
        using var request = new HttpRequestMessage(method, url);
        if (json is not null)
        {
            request.Content = new StringContent(json, Encoding.UTF8, "application/json");
        }
        if (tenantId is { } id)
        {
            request.Headers.Add("tenant-id", id.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
        if (token is not null)
        {
            request.Headers.Add("Authorization", "Bearer " + token);
        }
        if (origin is not null)
        {
            request.Headers.Add("Origin", origin);
        }
        var response = await fixture.Client.SendAsync(request, Ct);
        var text = await response.Content.ReadAsStringAsync(Ct);
        Assert.True(response.StatusCode == HttpStatusCode.OK, $"HTTP {(int)response.StatusCode}: {text}");
        using var document = JsonDocument.Parse(text);
        return (document.RootElement.Clone(), response);
    }

    private static void AssertCors(HttpResponseMessage response)
    {
        Assert.True(response.Headers.TryGetValues("Access-Control-Allow-Origin", out var origins), "缺少 Access-Control-Allow-Origin");
        Assert.Equal([Origin], origins);
        Assert.True(response.Headers.TryGetValues("Access-Control-Allow-Credentials", out var credentials));
        Assert.Equal(["true"], credentials);
        Assert.Contains("Origin", response.Headers.Vary);
    }

    [Fact]
    public async Task MemberTokenIsRejectedOnAdminEndpoints()
    {
        var member = await MemberTokenAsync();

        Http.AssertError((await SendRawAsync(HttpMethod.Get, PermissionInfo, token: member)).Body, 403, "没有该操作权限");
        // 免登录接口同样先过用户类型校验
        Http.AssertError((await SendRawAsync(HttpMethod.Get, "/admin-api/system/tenant/simple-list", token: member)).Body,
            403, "没有该操作权限");
    }

    [Fact]
    public async Task RouteMatchingFollowsJavaCaseAndTrailingSlash()
    {
        var member = await MemberTokenAsync();
        var (_, admin, _, _) = await Http.LoginAsync(fixture.Client);

        // 大小写不同：Java 认不出用户类型也匹配不到处理器，按未匹配的路由返回；ASP.NET 路由命中的 Action 不能执行
        const string upper = "/ADMIN-API/system/auth/get-permission-info";
        Http.AssertError((await SendRawAsync(HttpMethod.Get, upper)).Body, 401, "账号未登录");
        Http.AssertError((await SendRawAsync(HttpMethod.Get, upper, token: member)).Body,
            404, "请求地址不存在:ADMIN-API/system/auth/get-permission-info");
        Http.AssertError((await SendRawAsync(HttpMethod.Get, upper, token: admin)).Body,
            404, "请求地址不存在:ADMIN-API/system/auth/get-permission-info");
        // 方法不对且大小写不同：没有按 Java 规则匹配到的路径，返回 404 而不是 405
        Http.AssertError((await SendRawAsync(HttpMethod.Delete, "/ADMIN-API/system/auth/login", token: admin)).Body,
            404, "请求地址不存在:ADMIN-API/system/auth/login");
        // 多余的结尾斜杠：消息里的资源路径不带结尾斜杠（Java 实跑 jrun.x142vT test_auth_login.py:242）
        Http.AssertError((await SendRawAsync(HttpMethod.Get, PermissionInfo + "/", token: admin)).Body,
            404, "请求地址不存在:admin-api/system/auth/get-permission-info");
        // 正常路径不受影响
        Http.AssertSuccess((await SendRawAsync(HttpMethod.Get, PermissionInfo, token: admin)).Body);
        Http.AssertError((await SendRawAsync(HttpMethod.Delete, Login, token: admin)).Body,
            405, "请求方法不正确:Request method 'DELETE' is not supported");
    }

    /// <summary>请求防火墙在认证之前拒绝（非标准方法取自 Java 9be291b8 实跑，编码与方括号取自其 Tomcat 10.1.55 实跑）；编码后的写法照常进入认证。</summary>
    [Theory]
    [InlineData("TRACE", "/admin-api/system/user/page")]
    [InlineData("PROPFIND", "/admin-api/system/user/page")]
    [InlineData("GET", "/admin-api/system/user/page%ff")]
    [InlineData("GET", "/admin-api/system/user/page?ids[]=1")]
    public async Task FirewallRejectsBeforeAuthentication(string method, string url)
    {
        using var request = new HttpRequestMessage(new HttpMethod(method), url);
        using var response = await fixture.Client.SendAsync(request, Ct);
        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Empty(await response.Content.ReadAsByteArrayAsync(Ct));

        Http.AssertError((await SendRawAsync(HttpMethod.Get, "/admin-api/system/user/page?ids%5B%5D=1")).Body, 401, "账号未登录");
    }

    [Fact]
    public async Task ErrorResponsesKeepCorsHeaders()
    {
        // 业务异常（异常中间件写出）；用不存在的账号，不影响其它用例按 admin 统计的登录失败日志
        var (bad, badResponse) = await SendRawAsync(HttpMethod.Post, Login,
            """{"username":"corsnobody","password":"wrong-password"}""", origin: Origin);
        Http.AssertError(bad, 1_002_000_000, "登录失败，账号密码不正确");
        AssertCors(badResponse);
        badResponse.Dispose();

        // 参数校验失败（MVC 结果）、请求体语法错误（系统异常）、未登录（认证处理器）、租户越权（守卫抛出）
        var (invalid, invalidResponse) = await SendRawAsync(HttpMethod.Post, Login, """{"username":"a","password":"x"}""", origin: Origin);
        Http.AssertError(invalid, 400, "请求参数不正确:账号长度为 4-30 位");
        AssertCors(invalidResponse);
        invalidResponse.Dispose();

        var (broken, brokenResponse) = await SendRawAsync(HttpMethod.Post, Login, "{", origin: Origin);
        Http.AssertError(broken, 500, "系统异常");
        AssertCors(brokenResponse);
        brokenResponse.Dispose();

        var (anonymous, anonymousResponse) = await SendRawAsync(HttpMethod.Get, PermissionInfo, origin: Origin);
        Http.AssertError(anonymous, 401, "账号未登录");
        AssertCors(anonymousResponse);
        anonymousResponse.Dispose();

        var (_, admin, _, _) = await Http.LoginAsync(fixture.Client);
        var (crossTenant, crossResponse) = await SendRawAsync(HttpMethod.Get, PermissionInfo, token: admin, origin: Origin, tenantId: 121);
        Http.AssertError(crossTenant, 403, "您无权访问该租户的数据");
        AssertCors(crossResponse);
        crossResponse.Dispose();

        // 成功响应也只有一份跨域头
        var (ok, okResponse) = await SendRawAsync(HttpMethod.Get, PermissionInfo, token: admin, origin: Origin);
        Http.AssertSuccess(ok);
        AssertCors(okResponse);
        Assert.Equal(1, okResponse.Headers.Vary.Count(value => value == "Origin"));
        okResponse.Dispose();
    }

    [Fact]
    public async Task BoxedIntegerEmptyStringIsNull()
    {
        // socialType 是 Java 盒装 Integer：空串与 "null" 得到 null，按普通账号密码登录处理（不触发 @InEnum 与社交校验）
        foreach (var value in new[] { "\"\"", "\" \"", "\"null\"", "null" })
        {
            var (body, response) = await SendRawAsync(HttpMethod.Post, Login,
                $$"""{"username":"admin","password":"admin123","socialType":{{value}}}""");
            Assert.True(body.GetProperty("code").GetInt32() == 0, value + " → " + body);
            response.Dispose();
        }
        var (number, numberResponse) = await SendRawAsync(HttpMethod.Post, Login,
            """{"username":"admin","password":"admin123","socialType":"11"}""");
        Http.AssertError(number, 400, "请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]");
        numberResponse.Dispose();
    }
}
