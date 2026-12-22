using System.Text.Json;
using Xunit;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Db;

namespace Yudao.IntegrationTests;

/// <summary>
/// API 访问日志与错误日志的写入与管理端接口。断言来源（Java 9be291b8）：ApiAccessLogFilter（/admin-api 下请求结束后异步写入，
/// 参数表与 JSON 请求体脱敏，CommonResult 经统一响应写出时才有结果码）、GlobalExceptionHandler#createExceptionLog（系统异常写错误日志）、
/// ApiErrorLogServiceImpl#updateApiErrorLogProcess、两张表按租户读写。
/// </summary>
public sealed class ApiLogHttpTests(ServerFixture fixture)
{
    /// <summary>infra_api_access_log 的一行（SqlSugar 按属性名映射，需要无参构造）。</summary>
    public sealed class AccessRow
    {
        public long Id { get; set; }

        public long UserId { get; set; }

        public int UserType { get; set; }

        public string RequestMethod { get; set; } = "";

        public string RequestUrl { get; set; } = "";

        public string? RequestParams { get; set; }

        public string? OperateModule { get; set; }

        public string? OperateName { get; set; }

        public int? OperateType { get; set; }

        public int ResultCode { get; set; }

        public string? ResultMsg { get; set; }

        public long TenantId { get; set; }

        public string? Creator { get; set; }

        public string? Updater { get; set; }

        public string ApplicationName { get; set; } = "";
    }

    /// <summary>infra_api_error_log 的异常文本列。</summary>
    public sealed class ErrorTextRow
    {
        public string Message { get; set; } = "";

        public string RootCause { get; set; } = "";

        public string StackTrace { get; set; } = "";
    }

    /// <summary>访问日志异步写入：按 request_url 与请求参数里的标记轮询，最多等 10 秒。</summary>
    private async Task<AccessRow> WaitAccessAsync(string url, string marker)
    {
        for (var i = 0; i < 100; i++)
        {
            var rows = await fixture.Db.Create().Ado.SqlQueryAsync<AccessRow>(
                "SELECT id AS Id, user_id AS UserId, user_type AS UserType, request_method AS RequestMethod, request_url AS RequestUrl, " +
                "request_params AS RequestParams, operate_module AS OperateModule, operate_name AS OperateName, operate_type AS OperateType, " +
                "result_code AS ResultCode, result_msg AS ResultMsg, tenant_id AS TenantId, creator AS Creator, updater AS Updater, application_name AS ApplicationName " +
                "FROM infra_api_access_log WHERE request_url = @url AND request_params LIKE @marker ORDER BY id DESC",
                new { url, marker = "%" + marker + "%" });
            if (rows.Count > 0)
            {
                return rows[0];
            }
            await Task.Delay(100, AdminSeed.Ct);
        }
        throw new Xunit.Sdk.XunitException($"没有等到访问日志 {url} {marker}");
    }

    private async Task<long> WaitErrorAsync(string marker)
    {
        for (var i = 0; i < 100; i++)
        {
            var id = await AdminSeed.ScalarAsync(fixture,
                "SELECT COALESCE(MAX(id), 0) FROM infra_api_error_log WHERE request_params LIKE @marker", new { marker = "%" + marker + "%" });
            if (id > 0)
            {
                return id;
            }
            await Task.Delay(100, AdminSeed.Ct);
        }
        throw new Xunit.Sdk.XunitException($"没有等到错误日志 {marker}");
    }

    private async Task<string> UsernameAsync(long userId) =>
        (await fixture.Db.Create().Ado.SqlQueryAsync<string>("SELECT username FROM system_users WHERE id = @userId", new { userId }))[0];

    private Task<List<ErrorTextRow>> ErrorTextsAsync(long id) =>
        fixture.Db.Create().Ado.SqlQueryAsync<ErrorTextRow>(
            "SELECT exception_message AS Message, exception_root_cause_message AS RootCause, exception_stack_trace AS StackTrace " +
            "FROM infra_api_error_log WHERE id = @id", new { id });

    /// <summary>
    /// 表单体的边界（dotnet/AGENTS.md 第 13 节「请求参数」）：超出 ASP.NET Core 默认的 1024 个键时读取失败，接口按系统异常返回，
    /// 访问日志只记查询串；非法的百分号编码原样保留（Java URLDecoder 抛异常，没有实跑对照）。
    /// </summary>
    [Fact]
    public async Task FormOverLimitAndIllegalPercentEncoding()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = "it" + AdminSeed.Tag();
        using var form = new FormUrlEncodedContent(Enumerable.Range(0, 1025).Select(i => KeyValuePair.Create("k" + i, "v")));
        var result = await Http.SendAsync(fixture.Client, HttpMethod.Put,
            $"/admin-api/infra/api-error-log/update-status?marker={tag}", form, 1, token);
        // ASP.NET 的表单值提供器读取失败，模型校验按 400 报出框架消息（Java 的 FormContentFilter 没有键数上限，会走到缺 id）
        Assert.Equal(400, result.GetProperty("code").GetInt32());
        Assert.StartsWith("请求参数不正确:Failed to read the request form.", result.GetProperty("msg").GetString(), StringComparison.Ordinal);
        var row = await WaitAccessAsync("/admin-api/infra/api-error-log/update-status", tag);
        Assert.Equal(400, row.ResultCode);
        Assert.Equal("{\"query\":" + JsonText.Quote(new ParamMap([("marker", [tag])]).ToJson(null)) + ",\"body\":null}", row.RequestParams);

        var percentTag = "it" + AdminSeed.Tag();
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/config/page?pageNo=1&pageSize=10&key=%zz{percentTag}", token));
        row = await WaitAccessAsync("/admin-api/infra/config/page", percentTag);
        Assert.Contains("\\\"key\\\":\\\"%zz" + percentTag + "\\\"", row.RequestParams, StringComparison.Ordinal);
    }

    [Fact]
    public async Task AccessLogColumnsAndSanitizing()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = "it" + AdminSeed.Tag();

        // 成功：查询串里的 token 删除，其余参数按 Java HashMap 顺序输出
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/config/page?pageNo=1&pageSize=10&key={tag}&token=secret-{tag}", token));
        var row = await WaitAccessAsync("/admin-api/infra/config/page", tag);
        var expectedQuery = new ParamMap([("pageNo", ["1"]), ("pageSize", ["10"]), ("key", [tag]), ("token", ["x"])]).ToJson(null);
        Assert.Equal("{\"query\":" + JsonText.Quote(expectedQuery) + ",\"body\":null}", row.RequestParams);
        Assert.Equal((1L, 2, "GET", "管理后台 - 参数配置", "获取参数配置分页", (int?)1, 0, "", 1L, "yudao-server"),
            (row.UserId, row.UserType, row.RequestMethod, row.OperateModule, row.OperateName, row.OperateType, row.ResultCode, row.ResultMsg,
                row.TenantId, row.ApplicationName));
        Assert.Null(row.Creator);
        Assert.Null(row.Updater);

        // JSON 请求体：默认敏感键与参数配置的 value（家族约定多删）都不记
        var createTag = "it" + AdminSeed.Tag();
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Post, "/infra/config/create", token,
            new { category = "it", name = createTag, key = "it.apilog." + createTag, value = "v-secret", visible = true, password = "p" }));
        row = await WaitAccessAsync("/admin-api/infra/config/create", createTag);
        Assert.Equal("{\"query\":null,\"body\":" + JsonText.Quote(
            $"{{\"category\":\"it\",\"name\":\"{createTag}\",\"key\":\"it.apilog.{createTag}\",\"visible\":true}}") + "}", row.RequestParams);
        Assert.Equal(((int?)2, 0), (row.OperateType, row.ResultCode));

        // MVC 内的参数错误：结果码与提示照记
        var missingTag = "it" + AdminSeed.Tag();
        AdminSeed.AssertInvalid(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/config/page?pageNo=1&pageSize=0&key={missingTag}", token),
            "每页条数最小值为 1");
        row = await WaitAccessAsync("/admin-api/infra/config/page", missingTag);
        Assert.Equal((400, "请求参数不正确:每页条数最小值为 1"), (row.ResultCode, row.ResultMsg));

        // 过滤器阶段的 401：没有处理器信息（模块、操作名为 NULL，操作分类取列默认值 0），结果码记 0 与空串，匿名用户的类型按路径
        var anonymousTag = "it" + AdminSeed.Tag();
        Http.AssertError(await Http.SendAsync(fixture.Client, HttpMethod.Get, $"/admin-api/infra/config/page?key={anonymousTag}"), 401, "账号未登录");
        row = await WaitAccessAsync("/admin-api/infra/config/page", anonymousTag);
        Assert.Equal((0L, 2, (string?)null, (string?)null, (int?)0, 0, ""),
            (row.UserId, row.UserType, row.OperateModule, row.OperateName, row.OperateType, row.ResultCode, row.ResultMsg));

        // 404：进入 DispatcherServlet，结果码照记，没有处理器
        var notFoundTag = "it" + AdminSeed.Tag();
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/not-exists?x={notFoundTag}", token), 404,
            "请求地址不存在:admin-api/infra/not-exists");
        row = await WaitAccessAsync("/admin-api/infra/not-exists", notFoundTag);
        Assert.Equal(((string?)null, 404), (row.OperateModule, row.ResultCode));
    }

    [Fact]
    public async Task ErrorLogAndProcessStatus()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = "it" + AdminSeed.Tag();
        // 空集合的 selectByIds 生成 IN ()，按系统异常
        AdminSeed.AssertSystemError(await AdminSeed.CallAsync(fixture, HttpMethod.Delete, $"/infra/config/delete-list?ids=&marker={tag}", token));
        var id = await WaitErrorAsync(tag);
        var access = await WaitAccessAsync("/admin-api/infra/config/delete-list", tag);
        Assert.Equal((500, "系统异常"), (access.ResultCode, access.ResultMsg));

        var got = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/api-error-log/get?id={id}", token));
        Assert.Equal(("System.InvalidOperationException", "/admin-api/infra/config/delete-list", "DELETE", 0, 1L, 2),
            (got.GetProperty("exceptionName").GetString(), got.GetProperty("requestUrl").GetString(), got.GetProperty("requestMethod").GetString(),
                got.GetProperty("processStatus").GetInt32(), got.GetProperty("userId").GetInt64(), got.GetProperty("userType").GetInt32()));
        // 异常列只记安全摘要（家族防御取舍）：类型简称，调用栈不带消息原文
        Assert.Equal("InvalidOperationException", got.GetProperty("exceptionMessage").GetString());
        Assert.StartsWith("System.InvalidOperationException\n   at ", got.GetProperty("exceptionStackTrace").GetString(), StringComparison.Ordinal);
        Assert.Equal("Yudao.Module.Infra.Config.ConfigService", got.GetProperty("exceptionClassName").GetString());
        Assert.Equal("DeleteConfigListAsync", got.GetProperty("exceptionMethodName").GetString());
        var expectedQuery = new ParamMap([("ids", [""]), ("marker", [tag])]).ToJson(null);
        Assert.Equal("{\"query\":" + expectedQuery + ",\"body\":null}", got.GetProperty("requestParams").GetString());
        Assert.Equal(JsonValueKind.Null, got.GetProperty("processTime").ValueKind);
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM infra_api_error_log WHERE id = @id AND creator = '1' AND tenant_id = 1 AND process_user_id = 0", new { id }));

        var page = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            "/infra/api-error-log/page?pageNo=1&pageSize=100&processStatus=0&requestUrl=/infra/config/delete-list", token));
        Assert.Contains(page.GetProperty("list").EnumerateArray(), item => item.GetProperty("id").GetInt64() == id);

        // 处理：只有未处理的能标记，处理状态取值不校验
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Put, $"/infra/api-error-log/update-status?id={id}&processStatus=2", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM infra_api_error_log WHERE id = @id AND process_status = 2 AND process_user_id = 1 AND process_time IS NOT NULL AND updater = '1'",
            new { id }));
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, $"/infra/api-error-log/update-status?id={id}&processStatus=1", token),
            1_001_002_001, "API 错误日志已处理");
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, "/infra/api-error-log/update-status?id=999999999&processStatus=1", token),
            1_001_002_000, "API 错误日志不存在");
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, $"/infra/api-error-log/update-status?id={id}", token),
            400, "请求参数缺失:processStatus");
        Assert.Equal(0, Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            $"/infra/api-error-log/page?processStatus=0&requestUrl={tag}", token)).GetProperty("total").GetInt64());
    }

    [Fact]
    public async Task ErrorLogTextHasNoSqlParameterValues()
    {
        // 写库失败（remark 列宽 500，严格模式 Data too long）：错误日志的异常列只有异常类型、驱动错误号与调用栈，不带 SQL 参数值，
        // 也不带驱动消息原文（合成标记值验证）；请求体照常进 request_params
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var (userId, _, _) = await AdminSeed.GrantedUserAsync(fixture, 1, []);
        var username = await UsernameAsync(userId);
        var marker = "it" + AdminSeed.Tag();
        // SQL Server 脚本的列宽是 MySQL 的两倍（nvarchar(1000)）
        var remark = marker + new string('x', fixture.IsSqlServer ? 1100 : 600);
        AdminSeed.AssertSystemError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, "/system/user/update", token,
            new { id = userId, username, nickname = username, remark }));
        var id = await WaitErrorAsync(marker);
        var texts = Assert.Single(await ErrorTextsAsync(id));
        // 驱动异常的安全摘要按方言（dotnet/AGENTS.md 第 13 节）：MySQL 记错误号、错误名与 SQLSTATE，PostgreSQL 只记 SQLSTATE（varchar(500) 超长同为 22001），
        // SQL Server 记错误号与状态（2628 的消息原文带被截断的值）
        Assert.Equal(fixture.Db.Dialect switch
        {
            DbDialect.PostgreSql => "PostgresException: PostgreSQL SQLSTATE 22001",
            DbDialect.SqlServer => "SqlException: SQL Server 2628 State 1",
            _ => "MySqlException: MySQL 1406 DataTooLong SQLSTATE 22001",
        }, texts.RootCause);
        Assert.DoesNotContain("Data too long", texts.StackTrace, StringComparison.Ordinal);
        Assert.DoesNotContain("would be truncated", texts.StackTrace, StringComparison.Ordinal);
        Assert.DoesNotContain("value too long", texts.StackTrace, StringComparison.Ordinal);
        Assert.DoesNotContain(marker, texts.Message, StringComparison.Ordinal);
        Assert.DoesNotContain(marker, texts.RootCause, StringComparison.Ordinal);
        Assert.DoesNotContain(marker, texts.StackTrace, StringComparison.Ordinal);
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE id = @userId AND remark IS NULL", new { userId }));
    }

    [Fact]
    public async Task ErrorLogTenantIsolation()
    {
        // 根租户的错误日志：另一租户有查询与处理权限的用户读不到、也处理不了（Java 两张表都按租户过滤）
        var adminToken = await AdminSeed.AdminTokenAsync(fixture);
        var tag = "it" + AdminSeed.Tag();
        AdminSeed.AssertSystemError(await AdminSeed.CallAsync(fixture, HttpMethod.Delete, $"/infra/config/delete-list?ids=&marker={tag}", adminToken));
        var id = await WaitErrorAsync(tag);

        var tenant2 = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, token2) = await AdminSeed.GrantedUserAsync(fixture, tenant2,
            ["infra:api-error-log:query", "infra:api-error-log:update-status"]);
        Assert.Equal(JsonValueKind.Null,
            Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/api-error-log/get?id={id}", token2, tenantId: tenant2)).ValueKind);
        var page = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            "/infra/api-error-log/page?pageNo=1&pageSize=100&requestUrl=/infra/config/delete-list", token2, tenantId: tenant2));
        Assert.DoesNotContain(page.GetProperty("list").EnumerateArray(), item => item.GetProperty("id").GetInt64() == id);
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, $"/infra/api-error-log/update-status?id={id}&processStatus=1", token2,
            tenantId: tenant2), 1_001_002_000, "API 错误日志不存在");
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM infra_api_error_log WHERE id = @id AND tenant_id = 1 AND process_status = 0 AND process_user_id = 0", new { id }));

        // 本租户仍可处理
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Put, $"/infra/api-error-log/update-status?id={id}&processStatus=1", adminToken));
    }

    [Fact]
    public async Task PermissionsAndTenantIsolation()
    {
        var adminToken = await AdminSeed.AdminTokenAsync(fixture);
        var (_, _, noPermission) = await AdminSeed.GrantedUserAsync(fixture, 1, []);
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/infra/api-access-log/page", noPermission), 403, "没有该操作权限");
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Get, "/infra/api-error-log/page", noPermission), 403, "没有该操作权限");
        Http.AssertError(await AdminSeed.CallAsync(fixture, HttpMethod.Put, "/infra/api-error-log/update-status?id=1&processStatus=1", noPermission),
            403, "没有该操作权限");

        // 另一租户的用户访问自己的接口：日志写在它的租户下，两个租户互相看不到
        var tenant2 = await AdminSeed.CreateTenantAsync(fixture);
        var (user2, _, token2) = await AdminSeed.GrantedUserAsync(fixture, tenant2, ["infra:api-access-log:query"]);
        var tag = "it" + AdminSeed.Tag();
        Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/api-access-log/page?pageNo=1&pageSize=10&requestUrl={tag}",
            token2, tenantId: tenant2));
        var row = await WaitAccessAsync("/admin-api/infra/api-access-log/page", tag);
        Assert.Equal((user2, tenant2, "管理后台 - API 访问日志", "获得API 访问日志分页"), (row.UserId, row.TenantId, row.OperateModule, row.OperateName));

        var own = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/api-access-log/get?id={row.Id}", token2, tenantId: tenant2));
        Assert.Equal(row.Id, own.GetProperty("id").GetInt64());
        Assert.Equal(["id", "traceId", "userId", "userType", "applicationName", "requestMethod", "requestUrl", "requestParams", "responseBody",
                "userIp", "userAgent", "operateModule", "operateName", "operateType", "beginTime", "endTime", "duration", "resultCode", "resultMsg",
                "createTime"],
            own.EnumerateObject().Select(property => property.Name).ToArray());
        Assert.Equal(JsonValueKind.Null,
            Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get, $"/infra/api-access-log/get?id={row.Id}", adminToken)).ValueKind);
        var page = Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            $"/infra/api-access-log/page?pageNo=1&pageSize=100&userId={user2}&requestUrl=/infra/api-access-log/page", token2, tenantId: tenant2));
        Assert.All(page.GetProperty("list").EnumerateArray(), item => Assert.Equal(user2, item.GetProperty("userId").GetInt64()));
        Assert.Contains(page.GetProperty("list").EnumerateArray(), item => item.GetProperty("id").GetInt64() == row.Id);
        Assert.Equal(0, Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            $"/infra/api-access-log/page?userId={user2}", adminToken)).GetProperty("total").GetInt64());
        var future = Uri.EscapeDataString("2999-01-01 00:00:00");
        Assert.Equal(0, Http.AssertSuccess(await AdminSeed.CallAsync(fixture, HttpMethod.Get,
            $"/infra/api-access-log/page?userId={user2}&beginTime={future}&beginTime={future}&duration=0&resultCode=0", token2, tenantId: tenant2))
            .GetProperty("total").GetInt64());
    }
}
