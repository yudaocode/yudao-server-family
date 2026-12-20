using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// 定时任务日志管理端的只读接口。断言来源（Java 9be291b8）：JobLogController（get、page 都要 infra:job:query，page 带 @Valid）、
/// JobLogServiceImpl#getJobLog / getJobLogPage、JobLogMapper#selectPage（job_id、status 相等，handler_name 模糊，begin_time 不早于、
/// end_time 不晚于，按 id 倒序）、JobLogPageReqVO（beginTime、endTime 为 @DateTimeFormat 的 LocalDateTime）、JobLogRespVO 的字段顺序、
/// JobLogDO 的 @TenantIgnore。日志按调度执行器的写法直接写库（本服务的调度与执行器尚未实现），接口读的是库里已有的日志。
/// </summary>
public sealed class JobLogHttpTests(ServerFixture fixture)
{
    private Task<JsonElement> CallAsync(string url, string token, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, HttpMethod.Get, "/infra/job-log" + url, token, null, tenantId);

    /// <summary>按调度执行器（Java JobLogServiceImpl#createJobLog、updateJobLogResultAsync）留下的形态写一条日志。</summary>
    private Task<long> InsertLogAsync(long jobId, string handler, string param, int index, string begin, string end, string duration, int status, string result) =>
        AdminSeed.InsertAsync(fixture,
            "INSERT INTO infra_job_log (job_id, handler_name, handler_param, execute_index, begin_time, end_time, duration, status, result, creator, updater) "
            + $"VALUES (@jobId, @handler, {param}, @index, '{begin}', {end}, {duration}, @status, {result}, '', '')",
            new { jobId, handler, index, status });

    private static long[] Ids(JsonElement page) =>
        [.. page.GetProperty("list").EnumerateArray().Select(row => AdminSeed.AssertJavaLong(row.GetProperty("id")))];

    /// <summary>目标类型按 JobLogPageReqVO 字段的注解顺序（先 @DateTimeFormat、后 @Schema），与固定 Java 真实 Tomcat 的响应相同。</summary>
    private static string AnnotatedMismatch(string property, string value) =>
        $"Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property '{property}'; "
        + "Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat "
        + $"@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value [{value}]";

    [Fact]
    public async Task GetAndPageExistingLogs()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = AdminSeed.Tag();
        var jobId = 900_000_000L + Random.Shared.Next(1_000_000);
        var handler = "it" + tag + "Job";
        var done = await InsertLogAsync(jobId, handler, "'p1'", 1, "2026-01-02 03:00:00", "'2026-01-02 03:00:01'", "1000", 1, "'执行成功'");
        var running = await InsertLogAsync(jobId, handler, "NULL", 2, "2026-01-02 04:00:00", "NULL", "NULL", 0, "''");
        var failed = await InsertLogAsync(jobId + 1, "it" + tag + "Other", "'p2'", 1, "2026-01-03 05:00:00", "'2026-01-03 05:00:02'", "2000", 2, "'失败原因'");
        AdminSeed.Evidence($"job-log {(fixture.IsPostgres ? "postgresql" : "mysql")}: ids {done},{running},{failed}");

        var got = Http.AssertSuccess(await CallAsync($"/get?id={done}", token));
        Assert.Equal(["id", "jobId", "handlerName", "handlerParam", "executeIndex", "beginTime", "endTime", "duration", "status", "result", "createTime"],
            got.EnumerateObject().Select(property => property.Name).ToArray());
        Assert.Equal((done, jobId, handler, "p1", 1, 1000, 1, "执行成功"), (AdminSeed.AssertJavaLong(got.GetProperty("id")), got.GetProperty("jobId").GetInt64(),
            got.GetProperty("handlerName").GetString(), got.GetProperty("handlerParam").GetString(), got.GetProperty("executeIndex").GetInt32(),
            got.GetProperty("duration").GetInt32(), got.GetProperty("status").GetInt32(), got.GetProperty("result").GetString()));
        Assert.Equal(fixture.Clock.ToEpochMilli(new DateTime(2026, 1, 2, 3, 0, 0)), got.GetProperty("beginTime").GetInt64());
        Assert.Equal(fixture.Clock.ToEpochMilli(new DateTime(2026, 1, 2, 3, 0, 1)), got.GetProperty("endTime").GetInt64());
        Assert.Equal(JsonValueKind.Number, got.GetProperty("createTime").ValueKind);

        // 运行中的日志：结束时间、时长、参数为 null，结果为列默认的空串
        got = Http.AssertSuccess(await CallAsync($"/get?id={running}", token));
        Assert.Equal((JsonValueKind.Null, JsonValueKind.Null, JsonValueKind.Null, "", 0), (got.GetProperty("endTime").ValueKind,
            got.GetProperty("duration").ValueKind, got.GetProperty("handlerParam").ValueKind, got.GetProperty("result").GetString(), got.GetProperty("status").GetInt32()));
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync("/get?id=999999999999", token)).ValueKind);

        // 任务筛选、状态、处理器名模糊匹配，按编号倒序
        var page = Http.AssertSuccess(await CallAsync($"/page?pageNo=1&pageSize=10&jobId={jobId}", token));
        Assert.Equal(2, page.GetProperty("total").GetInt64());
        Assert.Equal([running, done], Ids(page));
        Assert.Equal([done], Ids(Http.AssertSuccess(await CallAsync($"/page?jobId={jobId}&status=1", token))));
        Assert.Equal([failed, running, done], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}", token))));
        Assert.Equal([failed], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}Oth", token))));
        Assert.Equal([failed, running, done], Ids(Http.AssertSuccess(await CallAsync($"/page?jobId=&status=&beginTime=&endTime=%20&pageSize=100&handlerName={tag}", token))));

        // beginTime 不早于、endTime 不晚于（@DateTimeFormat：yyyy-MM-dd HH:mm:ss，回退 ISO）；结束时间为 null 的日志不满足 endTime 条件
        Assert.Equal([failed, running], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}&beginTime=2026-01-02%2004:00:00", token))));
        Assert.Equal([failed, running], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}&beginTime=2026-01-02T04:00", token))));
        Assert.Equal([done], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}&endTime=2026-01-02%2003:00:01", token))));
        Assert.Equal([failed], Ids(Http.AssertSuccess(await CallAsync(
            $"/page?handlerName={tag}&beginTime=2026-01-02%2004:00:00&endTime=2026-01-03%2005:00:02", token))));
        Assert.Empty(Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}&beginTime=2026-01-02%2004:00:00&endTime=2026-01-03%2005:00:01", token))));
        Assert.Empty(Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}&endTime=2099-01-01%2000:00:00&status=0", token))));

        AdminSeed.AssertInvalid(await CallAsync("/page?beginTime=bad", token), AnnotatedMismatch("beginTime", "bad"));
        AdminSeed.AssertInvalid(await CallAsync("/page?endTime=2026-01-02%2003:00", token),
            AnnotatedMismatch("endTime", "2026-01-02 03:00"));
        AdminSeed.AssertInvalid(await CallAsync("/page?beginTime=2026-02-29T00:00", token), AnnotatedMismatch("beginTime", "2026-02-29T00:00"));
        AdminSeed.AssertInvalid(await CallAsync("/page?endTime=2026-01-02%2004:00:00.1", token), AnnotatedMismatch("endTime", "2026-01-02 04:00:00.1"));
        AdminSeed.AssertInvalid(await CallAsync("/page?jobId=x", token),
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Long' for property 'jobId'; For input string: \"x\"");
        AdminSeed.AssertInvalid(await CallAsync("/page?pageNo=1&pageSize=0", token), "每页条数最小值为 1");
    }

    [Fact]
    public async Task PermissionsAndTenantIgnore()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var tag = AdminSeed.Tag();
        var id = await InsertLogAsync(910_000_000L + Random.Shared.Next(1_000_000), "it" + tag + "Job", "NULL", 1, "2026-02-01 00:00:00", "NULL", "NULL", 0, "''");

        var (_, _, noPermission) = await AdminSeed.GrantedUserAsync(fixture, 1, ["infra:job:update"]);
        Http.AssertError(await CallAsync($"/get?id={id}", noPermission), 403, "没有该操作权限");
        Http.AssertError(await CallAsync("/page", noPermission), 403, "没有该操作权限");

        // @TenantIgnore：另一租户里只有 infra:job:query 的用户也能读到同一条日志
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, otherTenant) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["infra:job:query"]);
        Assert.Equal(id, AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallAsync($"/get?id={id}", otherTenant, tenantId)).GetProperty("id")));
        Assert.Equal([id], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}", otherTenant, tenantId))));
        Assert.Equal([id], Ids(Http.AssertSuccess(await CallAsync($"/page?handlerName={tag}", token))));
    }
}
