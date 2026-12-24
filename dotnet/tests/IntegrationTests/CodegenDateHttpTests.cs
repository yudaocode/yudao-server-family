using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Db;
using Yudao.Module.Infra.Itdate;

namespace Yudao.IntegrationTests;

/// <summary>
/// 代码生成的原生 DATE、DATETIME 查询条件在两种库上的真实链路：经 HTTP 导入专用表 <c>it_codegen_date</c>、改字段条件、预览，预览出的 C# 与
/// 入库的 <c>CodegenDate/</c> 逐字节一致（两种库导入得到同一份代码），再把这份生成的控制器挂进进程内服务，按 Java pageReqVO.vm 的类型发真实请求。
/// birthday 为相等（不带注解的 LocalDate），visit_date 为 BETWEEN（<c>@DateTimeFormat</c> 的 LocalDate[]），visit_time 为不小于（不带注解的
/// LocalDateTime）。修订前 birthday 的条件写成反引号列名的原生 SQL，PostgreSQL 报 42601（业务 500）；visit_date 按 LocalDateTime 绑定，
/// 纯日期报 400、含 T 的日期时间却通过。
/// </summary>
public sealed class CodegenDateHttpTests(ServerFixture fixture)
{
    private const string Table = "it_codegen_date";

    private static readonly string?[] NullTableName = [null];

    private static readonly string[] EmptyTableName = [""];

    private static readonly string[] CommaTableName = ["zzz_codegen_none,aaa_codegen_first"];

    private static readonly string[] InvalidTableName = ["["];

    private static readonly string[] CsFiles = ["ItDateDO.cs", "ItDateDtos.cs", "ItDateService.cs", "ItDateController.cs", "ItDateErrorCodes.cs"];

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, url, token, json);

    private async Task CreateTableAsync()
    {
        var db = fixture.Db.Create();
        await db.Ado.ExecuteCommandAsync($"DROP TABLE IF EXISTS {Table}");
        if (fixture.IsPostgres)
        {
            await db.Ado.ExecuteCommandAsync($"DROP SEQUENCE IF EXISTS {Table}_seq");
            await db.Ado.ExecuteCommandAsync(
                $"CREATE TABLE {Table} (id int8 NOT NULL, name varchar(64) NOT NULL, birthday date NULL, visit_date date NULL, visit_time timestamp NULL, "
                + "creator varchar(64) NULL DEFAULT '', create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP, updater varchar(64) NULL DEFAULT '', "
                + "update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP, deleted int2 NOT NULL DEFAULT 0, tenant_id int8 NOT NULL DEFAULT 0, PRIMARY KEY (id)); "
                + $"COMMENT ON TABLE {Table} IS '日期查询演示'; COMMENT ON COLUMN {Table}.id IS '编号'; COMMENT ON COLUMN {Table}.name IS '名字'; "
                + $"COMMENT ON COLUMN {Table}.birthday IS '出生日期'; COMMENT ON COLUMN {Table}.visit_date IS '到访日期'; "
                + $"COMMENT ON COLUMN {Table}.visit_time IS '到访时间'; COMMENT ON COLUMN {Table}.creator IS '创建者'; "
                + $"COMMENT ON COLUMN {Table}.create_time IS '创建时间'; COMMENT ON COLUMN {Table}.updater IS '更新者'; "
                + $"COMMENT ON COLUMN {Table}.update_time IS '更新时间'; COMMENT ON COLUMN {Table}.deleted IS '是否删除'; "
                + $"COMMENT ON COLUMN {Table}.tenant_id IS '租户编号'; CREATE SEQUENCE {Table}_seq START 1");
            return;
        }
        if (fixture.IsSqlServer)
        {
            await db.Ado.ExecuteCommandAsync(
                $"CREATE TABLE {Table} (id bigint NOT NULL PRIMARY KEY IDENTITY, name nvarchar(64) NOT NULL, birthday date NULL, visit_date date NULL, "
                + "visit_time datetime2 NULL, creator nvarchar(64) DEFAULT N'' NULL, create_time datetime2 DEFAULT CURRENT_TIMESTAMP NOT NULL, "
                + "updater nvarchar(64) DEFAULT N'' NULL, update_time datetime2 DEFAULT CURRENT_TIMESTAMP NOT NULL, deleted bit DEFAULT 0 NOT NULL, "
                + "tenant_id bigint DEFAULT 0 NOT NULL); "
                + AdminSeed.SqlServerComments(Table, "日期查询演示", ("id", "编号"), ("name", "名字"), ("birthday", "出生日期"), ("visit_date", "到访日期"),
                    ("visit_time", "到访时间"), ("creator", "创建者"), ("create_time", "创建时间"), ("updater", "更新者"), ("update_time", "更新时间"),
                    ("deleted", "是否删除"), ("tenant_id", "租户编号")));
            return;
        }
        await db.Ado.ExecuteCommandAsync(
            $"CREATE TABLE {Table} (id bigint NOT NULL AUTO_INCREMENT COMMENT '编号', name varchar(64) NOT NULL COMMENT '名字', "
            + "birthday date NULL COMMENT '出生日期', visit_date date NULL COMMENT '到访日期', visit_time datetime NULL COMMENT '到访时间', "
            + "creator varchar(64) NULL DEFAULT '' COMMENT '创建者', create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间', "
            + "updater varchar(64) NULL DEFAULT '' COMMENT '更新者', "
            + "update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间', "
            + "deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除', tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号', "
            + "PRIMARY KEY (id)) COMMENT = '日期查询演示'");
    }

    /// <summary>导入、按本用例改表与字段的条件、预览，返回 C# 文件名到内容。</summary>
    private async Task<Dictionary<string, string>> ImportAndPreviewAsync(string token)
    {
        await CreateTableAsync();
        var tableId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
            new { dataSourceConfigId = 0, tableNames = new[] { Table } }))[0].GetInt64();
        var detail = JsonNode.Parse(Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/infra/codegen/detail?tableId={tableId}", token)).GetRawText())!;
        var table = detail["table"]!.AsObject();
        table["moduleName"] = "infra";
        table["businessName"] = "itdate";
        table["className"] = "ItDate";
        table["classComment"] = "日期查询演示";
        table["parentMenuId"] = 1;
        var conditions = new Dictionary<string, (bool List, string Condition)>
        {
            ["name"] = (true, "LIKE"),
            ["birthday"] = (true, "="),
            ["visit_date"] = (true, "BETWEEN"),
            ["visit_time"] = (true, ">="),
            ["create_time"] = (false, "BETWEEN"),
        };
        foreach (var column in detail["columns"]!.AsArray().Select(node => node!.AsObject()))
        {
            if (conditions.TryGetValue(column["columnName"]!.GetValue<string>(), out var setting))
            {
                column["listOperation"] = setting.List;
                column["listOperationCondition"] = setting.Condition;
            }
        }
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/infra/codegen/update", token,
            new StringContent(detail.ToJsonString(), Encoding.UTF8, "application/json")));
        var files = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/infra/codegen/preview?tableId={tableId}", token));
        return files.EnumerateArray()
            .Where(file => file.GetProperty("filePath").GetString()!.EndsWith(".cs", StringComparison.Ordinal))
            .ToDictionary(file => Path.GetFileName(file.GetProperty("filePath").GetString()!), file => file.GetProperty("code").GetString()!);
    }

    /// <summary>
    /// 预览出的 C# 与入库的生成文件一致；不一致时把本轮预览写到运行目录的 codegen-date/（YUDAO_IT_RUN_DIR），核对后覆盖 CodegenDate/。
    /// </summary>
    private static void AssertCheckedIn(Dictionary<string, string> preview)
    {
        Assert.Equal(CsFiles.Order(StringComparer.Ordinal), preview.Keys.Order(StringComparer.Ordinal));
        var dir = Path.Combine(AppContext.BaseDirectory, "CodegenDate");
        var diff = CsFiles.Where(name => !System.IO.File.Exists(Path.Combine(dir, name)) || System.IO.File.ReadAllText(Path.Combine(dir, name)) != preview[name]).ToList();
        if (diff.Count > 0 && Environment.GetEnvironmentVariable("YUDAO_IT_RUN_DIR") is { Length: > 0 } run)
        {
            var target = Path.Combine(run, "codegen-date");
            Directory.CreateDirectory(target);
            foreach (var (name, code) in preview)
            {
                System.IO.File.WriteAllText(Path.Combine(target, name), code, new UTF8Encoding(false));
            }
        }
        Assert.Empty(diff);
    }

    /// <summary>
    /// 标量（birthday，pageReqVO.vm 的字段带 <c>@Schema</c>）的目标类型前带 <c>@Schema</c>（同 LocalDateTime 标量的 Java MockMvc 实跑，LocalDate 按同一
    /// TypeDescriptor 规则推断）；BETWEEN 整体设置失败回退的是不带注解的转换，目标类型不带注解。
    /// </summary>
    private static string LocalDateMismatch(string type, string value) =>
        $"Failed to convert property value of type 'java.lang.String' to required type '{type}' for property '{(type.EndsWith("[]", StringComparison.Ordinal) ? "visitDate" : "birthday")}'; "
        + $"Failed to convert from type [java.lang.String] to type [{(type.EndsWith("[]", StringComparison.Ordinal) ? "" : "@io.swagger.v3.oas.annotations.media.Schema ")}java.time.LocalDate] for value [{value}]";

    /// <summary>
    /// 导入时 <c>tableNames</c> 的 null、空串成员照 Java <c>DatabaseTableServiceImpl#getTable</c>：<c>StrUtil.isNotEmpty(name)</c> 不成立时不加 include、
    /// 改加列表的 exclude，取排除系统表后按名排序的第一张（即 <c>db/table/list</c> 的第一项）；再按空串导入时报「表定义已经存在」，不新增行。
    /// </summary>
    [Fact]
    public async Task BlankTableNameImportsFirstListedTable()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        // PostgreSQL 根脚本的第一张表 dual 没有 id 的列注释，不能作为成功导入的夹具。
        if (fixture.IsPostgres)
        {
            Http.AssertError(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
                new { dataSourceConfigId = 0, tableNames = NullTableName }), 1_001_004_009, "数据库的表字段(id)注释未填写");
        }
        const string First = "aaa_codegen_first";
        const string ImportedIds = "SELECT id FROM infra_codegen_table WHERE table_name = @name";
        await fixture.Db.Create().Ado.ExecuteCommandAsync(fixture.Db.Dialect switch
        {
            DbDialect.PostgreSql => $"CREATE TABLE {First} (id bigint PRIMARY KEY); COMMENT ON TABLE {First} IS '首表'; COMMENT ON COLUMN {First}.id IS '编号'",
            DbDialect.SqlServer => $"CREATE TABLE {First} (id bigint PRIMARY KEY); " + AdminSeed.SqlServerComments(First, "首表", ("id", "编号")),
            _ => $"CREATE TABLE {First} (id bigint PRIMARY KEY COMMENT '编号') COMMENT = '首表'",
        });
        try
        {
            var first = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/infra/codegen/db/table/list?dataSourceConfigId=0", token))[0]
                .GetProperty("name").GetString()!;
            Assert.Equal(First, first);
            var ids = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
                new { dataSourceConfigId = 0, tableNames = NullTableName }));
            Assert.Equal(first, await AdminSeed.ScalarTextAsync(fixture, "SELECT table_name FROM infra_codegen_table WHERE id = @id",
                new { id = AdminSeed.AssertJavaLong(ids[0]) }));
            Http.AssertError(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
                new { dataSourceConfigId = 0, tableNames = EmptyTableName }), 1_001_004_002, "表定义已经存在");
            // 按逗号拆开后匹配到同一张表；不拆时是「导入的表不存在」
            Http.AssertError(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
                new { dataSourceConfigId = 0, tableNames = CommaTableName }), 1_001_004_002, "表定义已经存在");
            AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/infra/codegen/create-list", token,
                new { dataSourceConfigId = 0, tableNames = InvalidTableName }));
            Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_codegen_table WHERE table_name = @name", new { name = first }));
        }
        finally
        {
            await AdminSeed.ExecuteAsync(fixture, $"DELETE FROM infra_codegen_column WHERE table_id IN ({ImportedIds})", new { name = First });
            await AdminSeed.ExecuteAsync(fixture, "DELETE FROM infra_codegen_table WHERE table_name = @name", new { name = First });
            await AdminSeed.ExecuteAsync(fixture, $"DROP TABLE {First}");
        }
    }

    [Fact]
    public async Task GeneratedDateQueriesOnRealController()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        AssertCheckedIn(await ImportAndPreviewAsync(token));

        // 入库的生成代码挂进进程内服务（环境变量沿用 ServerFixture 设好的专用库与 Redis）
        await using var factory = new WebApplicationFactory<Program>().WithWebHostBuilder(builder => builder.ConfigureTestServices(services =>
        {
            services.AddItDate();
            services.AddControllers().AddApplicationPart(typeof(ItDateController).Assembly);
        }));
        using var client = factory.CreateClient();
        Task<JsonElement> CallGeneratedAsync(HttpMethod method, string url, object? json = null) =>
            Http.SendAsync(client, method, "/admin-api/infra/it-date" + url, json, 1, token);
        Task<JsonElement> PageAsync(string query) => CallGeneratedAsync(HttpMethod.Get, "/page?pageNo=1&pageSize=10&" + query);
        // 参数名里的方括号也要编码，未编码的会被请求防火墙拒绝（同 Tomcat）
        static string Q(string name, string value) => Uri.EscapeDataString(name) + "=" + Uri.EscapeDataString(value);
        async Task<long[]> IdsAsync(string query) =>
            [.. Http.AssertSuccess(await PageAsync(query)).GetProperty("list").EnumerateArray().Select(row => AdminSeed.AssertJavaLong(row.GetProperty("id")))];

        var first = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create",
            new { name = "日期一", birthday = "2000-01-02", visitDate = "2000-01-02", visitTime = "2000-01-02 10:00:00" })));
        var second = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create",
            new { name = "日期二", birthday = "2000-01-03", visitDate = "2000-01-03", visitTime = "2000-01-03 10:00:00" })));
        var got = Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={first}"));
        Assert.Equal("[2000,1,2]|[2000,1,2]", got.GetProperty("birthday").GetRawText() + "|" + got.GetProperty("visitDate").GetRawText());

        // 生成的导出接口保留查询条件，忽略分页限制。2000-01-02 对应 Excel 序列值 36527。
        const string Export = "/admin-api/infra/it-date/export-excel";
        var all = await Http.GetExcelAsync(client, Export + "?pageNo=1&pageSize=1", token);
        Assert.Equal([second, first], all.Select(row => row.GetLong("编号")));
        var exported = Assert.Single(await Http.GetExcelAsync(client, Export + "?birthday=2000-01-02", token));
        Assert.Equal("日期一", exported.GetText("名字"));
        Assert.Equal(36527L, exported.GetLong("出生日期"));

        // 相等（不带注解的 LocalDate）：修订前 PostgreSQL 上为反引号原生 SQL，业务 500（42601）
        Assert.Equal([first], await IdsAsync(Q("birthday", "2000-01-02")));
        Assert.Equal([second], await IdsAsync(Q("birthday", "2000-01-03")));
        Assert.Empty(await IdsAsync(Q("birthday", "2000-01-04")));
        AdminSeed.AssertInvalid(await PageAsync(Q("birthday", "2000-01-02T00:00:00")), LocalDateMismatch("java.time.LocalDate", "2000-01-02T00:00:00"));

        // BETWEEN（@DateTimeFormat 的 LocalDate[]）三种写法：纯日期可以；含 T 的日期时间报绑定错误；带空格的时分秒可以
        Assert.Equal([second], await IdsAsync(Q("visitDate", "2000-01-03,2000-01-03")));
        Assert.Equal([second, first], await IdsAsync(Q("visitDate", "2000-01-02")));
        AdminSeed.AssertInvalid(await PageAsync(Q("visitDate", "2000-01-02T00:00:00,2000-01-02T23:59:59")),
            LocalDateMismatch("java.time.LocalDate[]", "2000-01-02T00:00:00,2000-01-02T23:59:59"));
        Assert.Equal([first], await IdsAsync(Q("visitDate", "2000-01-02 00:00:00,2000-01-02 23:59:59")));
        Assert.Equal([first], await IdsAsync($"{Q("visitDate[0]", "2000-01-02")}&{Q("visitDate[1]", "2000-01-02 12:00:00")}"));

        // 不小于（不带注解的 LocalDateTime）：ISO 写法可以，带空格的写法报绑定错误
        Assert.Equal([second], await IdsAsync(Q("visitTime", "2000-01-03T00:00:00")));
        Assert.Equal([second, first], await IdsAsync(Q("visitTime", "2000-01-02t10:00")));
        AdminSeed.AssertInvalid(await PageAsync(Q("visitTime", "2000-01-03 00:00:00")),
            "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property 'visitTime'; "
            + "Failed to convert from type [java.lang.String] to type [@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value [2000-01-03 00:00:00]");
        // 生成的 index.vue 对非 BETWEEN 的 datetime 字段用 type="date"、value-format="YYYY-MM-DD" 的日期选择器（与 Java vue3 模板逐字节相同），
        // 管理端经 qs 原样提交纯日期；固定 Java 对不带注解的 LocalDateTime 同样报绑定错误（datetime-query-java-probe.tsv 的 createTime=2000-01-02）
        AdminSeed.AssertInvalid(await PageAsync(Q("visitTime", "2000-01-03")),
            "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property 'visitTime'; "
            + "Failed to convert from type [java.lang.String] to type [@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value [2000-01-03]");
        Assert.Equal([first], await IdsAsync($"{Q("birthday", "2000-01-02")}&{Q("visitDate", "2000-01-01,2000-01-02")}&{Q("visitTime", "2000-01-02T10:00:00")}"));

        // 生成编辑页（form.vue，与 Java vue3 模板逐字节相同）的日期控件都是 value-format="x"，提交毫秒数。期望值取固定 Java 9be291b8 同一 VO 的
        // POST、PUT 实跑（MockMvc + yudao 的 Jackson 配置与 GlobalExceptionHandler，dotnet/AGENTS.md 第 13 节「代码生成」）：LocalDateTime 收毫秒数
        // 照常保存；LocalDate 收毫秒数时 jsr310 LocalDateDeserializer 按纪元日解析、越界抛 DateTimeException，两边都是 500 系统异常、不写库
        var millis = fixture.Clock.ToEpochMilli(new DateTime(2000, 1, 4, 0, 0, 0));
        Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Put, "/update",
            new { id = second, name = "日期二", birthday = "2000-01-03", visitDate = "2000-01-03", visitTime = millis }));
        got = Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={second}"));
        Assert.Equal((millis, "[2000,1,3]"), (got.GetProperty("visitTime").GetInt64(), got.GetProperty("birthday").GetRawText()));
        Http.AssertError(await CallGeneratedAsync(HttpMethod.Post, "/create", new { name = "日期三", birthday = 947001600000L }), 500, "系统异常");
        Http.AssertError(await CallGeneratedAsync(HttpMethod.Put, "/update",
            new { id = second, name = "日期二", birthday = 947001600000L, visitDate = "2000-01-03", visitTime = millis + 86_400_000 }), 500, "系统异常");
        got = Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={second}"));
        Assert.Equal((millis, "[2000,1,3]"), (got.GetProperty("visitTime").GetInt64(), got.GetProperty("birthday").GetRawText()));
        // 同一 VO 的其它写法（同上 Java 实跑）：LocalDate 的文本、数组、纪元日可以，毫秒数的字符串报「请求参数类型错误:值」；LocalDateTime 的纯日期文本按当日零点
        foreach (var birthday in new object[] { "2000-01-02", new[] { 2000, 1, 2 }, 10958 })
        {
            var id = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new { name = "日期四", birthday })));
            Assert.Equal("[2000,1,2]", Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={id}")).GetProperty("birthday").GetRawText());
        }
        Http.AssertError(await CallGeneratedAsync(HttpMethod.Post, "/create", new { name = "日期五", birthday = "947001600000" }), 400, "请求参数类型错误:947001600000");
        var dateOnlyTime = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new { name = "日期六", visitTime = "2000-01-02" })));
        Assert.Equal(fixture.Clock.ToEpochMilli(new DateTime(2000, 1, 2)),
            Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={dateOnlyTime}")).GetProperty("visitTime").GetInt64());
        AdminSeed.Evidence($"codegen-date {fixture.Db.Dialect}: ids {first},{second}; EQ/BETWEEN/>= 查询与绑定错误按 Java 断言通过；"
            + "生成表单 DATETIME 毫秒数保存、DATE 毫秒数 500 不写库，与 Java 同 VO 实跑一致");
    }
}
