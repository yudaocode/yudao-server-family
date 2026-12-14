using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// System 登录日志查询的 HTTP 契约：分页条件（IP、账号模糊，status 成功/失败，登录时间范围）与按编号倒序、详情的字段、
/// 登录写入的记录可查、两租户隔离、权限码、分页参数校验。
/// 断言来源（Java 9be291b8）：LoginLogController、LoginLogMapper#selectPage、LoginLogRespVO、LoginResultEnum、TenantDatabaseInterceptor。
/// </summary>
public sealed class LoginLogHttpTests(ServerFixture fixture)
{
    private static readonly string[] RespFields =
        ["createTime", "id", "logType", "result", "traceId", "userAgent", "userId", "userIp", "userType", "username"];

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, null, tenantId);

    private Task<long> InsertLogAsync(long tenantId, string username, int result, string userIp, string createTime = "2026-01-02 03:04:05") =>
        AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_login_log (log_type, trace_id, user_id, user_type, username, result, user_ip, user_agent, create_time, tenant_id) " +
            "VALUES (100, '', 7, 2, @username, @result, @userIp, 'it-agent', @createTime, @tenantId)",
            // 按时间类型传参：PostgreSQL 的 timestamp 列不接受 text 参数
            new { username, result, userIp, createTime = DateTime.Parse(createTime, System.Globalization.CultureInfo.InvariantCulture), tenantId });

    private Task<string> UsernameAsync(long userId) =>
        fixture.Db.Create().Ado.GetStringAsync("SELECT username FROM system_users WHERE id = @userId", new { userId });

    private static long[] Ids(JsonElement page) => [.. page.GetProperty("list").EnumerateArray().Select(item => item.GetProperty("id").GetInt64())];

    private static long Total(JsonElement page) => page.GetProperty("total").GetInt64();

    [Fact]
    public async Task PageFiltersOrderAndDetail()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var user = "it-ll-" + AdminSeed.Tag();
        var ok = await InsertLogAsync(1, user + "-a", 0, "10.71.2.3");
        var badPassword = await InsertLogAsync(1, user + "-b", 10, "10.79.9.9");
        var captcha = await InsertLogAsync(1, user + "-c", 31, "10.71.2.4", "2001-02-03 04:05:06");
        var prefix = $"/system/login-log/page?pageNo=1&pageSize=10&username={user}";

        var all = Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix, token)));
        Assert.Equal(new[] { captcha, badPassword, ok }, all);
        // LoginResultEnum.SUCCESS = 0：true 只查成功，false 查 result > 0
        var succeeded = Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&status=true", token)));
        Assert.Equal(new[] { ok }, succeeded);
        var failed = Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&status=false", token)));
        Assert.Equal(new[] { captcha, badPassword }, failed);
        var byIp = Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&userIp=10.71.2", token)));
        Assert.Equal(new[] { captcha, ok }, byIp);
        var byTime = Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            prefix + "&createTime=2001-02-03%2000:00:00&createTime=2001-02-03%2023:59:59", token)));
        Assert.Equal(new[] { captcha }, byTime);
        // 空白条件不过滤（likeIfPresent 用 hasText）
        Assert.Equal(3L, Total(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&userIp=%20", token))));
        // Spring 的 String → Boolean：1、on、yes 为 true，0、off、no 为 false，空串为 null（不过滤）
        Assert.Equal(new[] { ok }, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&status=1", token))));
        Assert.Equal(new[] { captcha, badPassword }, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&status=off", token))));
        Assert.Equal(3L, Total(Http.AssertSuccess(await CallAsync(HttpMethod.Get, prefix + "&status=", token))));
        // 时间范围只给一项：betweenIfPresent 只加 >=
        Assert.Equal(new[] { badPassword, ok }, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            prefix + "&createTime=2026-01-01%2000:00:00", token))));
        // 翻页：total 仍是全部条数
        var second = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/page?pageNo=2&pageSize=2&username={user}", token));
        Assert.Equal(3L, Total(second));
        Assert.Equal(new[] { ok }, Ids(second));
        // MyBatis-Plus like 不转义通配符：_ 匹配任意一个字符
        Assert.Equal(3L, Total(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/login-log/page?pageNo=1&pageSize=10&username={user}-_", token))));

        var detail = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/get?id={badPassword}", token));
        Assert.Equal(RespFields, detail.EnumerateObject().Select(item => item.Name).Order(StringComparer.Ordinal).ToArray());
        Assert.Equal((badPassword, 100L, 7L, 2, 10), (detail.GetProperty("id").GetInt64(), detail.GetProperty("logType").GetInt64(),
            detail.GetProperty("userId").GetInt64(), detail.GetProperty("userType").GetInt32(), detail.GetProperty("result").GetInt32()));
        Assert.Equal(new[] { "", user + "-b", "10.79.9.9", "it-agent" }, new[]
        {
            detail.GetProperty("traceId").GetString(), detail.GetProperty("username").GetString(),
            detail.GetProperty("userIp").GetString(), detail.GetProperty("userAgent").GetString(),
        });
        Assert.Equal(JsonValueKind.Number, detail.GetProperty("createTime").ValueKind);
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/login-log/get?id=999999999", token)).ValueKind);

        // 分页参数带 @Valid；Boolean 转换失败是绑定错误
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/login-log/page?pageNo=1&pageSize=0", token), "每页条数最小值为 1");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/login-log/page?pageNo=1&pageSize=10&status=abc", token),
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Boolean' for property 'status'; Invalid boolean value [abc]");
    }

    [Fact]
    public async Task LoginIsLoggedPerTenantAndQueryNeedsPermission()
    {
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var (userId, _, token) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["system:login-log:query"]);
        var username = await UsernameAsync(userId);
        // 本租户的一条失败日志（根租户看来是别的租户的行）
        var tenantFailure = await InsertLogAsync(tenantId, username, 20, "10.72.0.1");
        // 根租户的一条同名日志：本租户的用户看不到
        var rootRow = await InsertLogAsync(1, username, 0, "10.72.0.2");

        // 本租户能查到登录时写入的成功日志（LoginLogTypeEnum.LOGIN_USERNAME = 100、UserTypeEnum.ADMIN = 2）
        var own = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/page?pageNo=1&pageSize=10&username={username}&status=true",
            token, tenantId));
        Assert.Equal(1L, Total(own));
        var row = own.GetProperty("list")[0];
        Assert.Equal((100L, userId, 2, 0), (row.GetProperty("logType").GetInt64(), row.GetProperty("userId").GetInt64(),
            row.GetProperty("userType").GetInt32(), row.GetProperty("result").GetInt32()));
        var detail = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/get?id={tenantFailure}", token, tenantId));
        Assert.Equal(tenantFailure, detail.GetProperty("id").GetInt64());
        // 本租户看不到根租户的行（分页与详情）
        Assert.Equal(2L, Total(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/login-log/page?pageNo=1&pageSize=10&username={username}", token, tenantId))));
        Assert.Equal(JsonValueKind.Null,
            Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/get?id={rootRow}", token, tenantId)).ValueKind);

        // 根租户的超级管理员看不到另一个租户的日志，只看到根租户的那条
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        Assert.Equal(JsonValueKind.Null,
            Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/login-log/get?id={tenantFailure}", admin)).ValueKind);
        Assert.Equal(new[] { rootRow }, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/login-log/page?pageNo=1&pageSize=10&username={username}", admin))));

        var (_, _, denied) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["system:post:query"]);
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/login-log/page?pageNo=1&pageSize=10", denied, tenantId), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, $"/system/login-log/get?id={tenantFailure}", denied, tenantId), 403, "没有该操作权限");
    }
}
