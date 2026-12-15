using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Module.Infra.Itnum;

namespace Yudao.IntegrationTests;

/// <summary>
/// 代码生成的数值、DATE、DATETIME 查询条件在两种库上的真实链路：经 HTTP 导入专用表 <c>it_codegen_num</c>、按管理端可选的条件改字段、预览，
/// 预览出的 C# 与入库的 <c>CodegenNum/</c> 逐字节一致（两种库导入得到同一份代码），再把这份生成的控制器挂进进程内服务发真实分页请求。
/// </summary>
public sealed class CodegenNumHttpTests(ServerFixture fixture)
{
    private const string Table = "it_codegen_num";

    private static readonly string[] CsFiles = ["ItNumDO.cs", "ItNumDtos.cs", "ItNumService.cs", "ItNumController.cs", "ItNumErrorCodes.cs"];

    /// <summary>字段与管理端可选的条件：数值的六种比较与 BETWEEN，非字符串字段（int、decimal、DATE、DATETIME）的 LIKE。</summary>
    private static readonly Dictionary<string, string> Conditions = new()
    {
        ["name"] = "LIKE",
        ["qty"] = ">",
        ["stock"] = "LIKE",
        ["serial"] = "BETWEEN",
        ["level"] = "BETWEEN",
        ["amount"] = "=",
        ["price"] = "!=",
        ["cost"] = "<=",
        ["discount"] = "BETWEEN",
        ["fee"] = "LIKE",
        ["score"] = ">=",
        ["weight"] = "=",
        ["ratio"] = "<",
        ["rate"] = "=",
        ["birthday"] = "LIKE",
        ["visit_time"] = "LIKE",
    };

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, url, token, json);

    private async Task CreateTableAsync()
    {
        var db = fixture.Db.Create();
        await db.Ado.ExecuteCommandAsync($"DROP TABLE IF EXISTS {Table}");
        (string Name, string MySql, string Postgres, string Comment)[] columns =
        [
            ("qty", "int", "int4", "数量"),
            ("stock", "int", "int4", "库存"),
            ("serial", "bigint", "int8", "序号"),
            ("level", "int", "int4", "级别"),
            ("amount", "decimal(10,2)", "numeric(10,2)", "金额"),
            ("price", "decimal(10,2)", "numeric(10,2)", "价格"),
            ("cost", "decimal(12,4)", "numeric(12,4)", "成本"),
            ("discount", "decimal(10,2)", "numeric(10,2)", "折扣"),
            ("fee", "decimal(10,2)", "numeric(10,2)", "费用"),
            ("score", "double", "float8", "得分"),
            ("weight", "double", "float8", "重量"),
            ("ratio", "float", "float4", "比例"),
            ("rate", "float", "float4", "费率"),
            ("birthday", "date", "date", "出生日期"),
            ("visit_time", "datetime", "timestamp", "到访时间"),
        ];
        if (fixture.IsPostgres)
        {
            await db.Ado.ExecuteCommandAsync($"DROP SEQUENCE IF EXISTS {Table}_seq");
            var sql = new StringBuilder($"CREATE TABLE {Table} (id int8 NOT NULL, name varchar(64) NOT NULL, ");
            foreach (var column in columns)
            {
                sql.Append(column.Name).Append(' ').Append(column.Postgres).Append(" NULL, ");
            }
            sql.Append("creator varchar(64) NULL DEFAULT '', create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP, updater varchar(64) NULL DEFAULT '', ")
                .Append("update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP, deleted int2 NOT NULL DEFAULT 0, tenant_id int8 NOT NULL DEFAULT 0, PRIMARY KEY (id)); ")
                .Append($"COMMENT ON TABLE {Table} IS '数值查询演示'; COMMENT ON COLUMN {Table}.id IS '编号'; COMMENT ON COLUMN {Table}.name IS '名字'; ");
            foreach (var column in columns)
            {
                sql.Append("COMMENT ON COLUMN " + Table + "." + column.Name + " IS '" + column.Comment + "'; ");
            }
            sql.Append($"COMMENT ON COLUMN {Table}.creator IS '创建者'; COMMENT ON COLUMN {Table}.create_time IS '创建时间'; ")
                .Append($"COMMENT ON COLUMN {Table}.updater IS '更新者'; COMMENT ON COLUMN {Table}.update_time IS '更新时间'; ")
                .Append($"COMMENT ON COLUMN {Table}.deleted IS '是否删除'; COMMENT ON COLUMN {Table}.tenant_id IS '租户编号'; CREATE SEQUENCE {Table}_seq START 1");
            await db.Ado.ExecuteCommandAsync(sql.ToString());
            return;
        }
        var mysql = new StringBuilder($"CREATE TABLE {Table} (id bigint NOT NULL AUTO_INCREMENT COMMENT '编号', name varchar(64) NOT NULL COMMENT '名字', ");
        foreach (var column in columns)
        {
            mysql.Append(column.Name + " " + column.MySql + " NULL COMMENT '" + column.Comment + "', ");
        }
        mysql.Append("creator varchar(64) NULL DEFAULT '' COMMENT '创建者', create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间', ")
            .Append("updater varchar(64) NULL DEFAULT '' COMMENT '更新者', ")
            .Append("update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间', ")
            .Append("deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除', tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号', ")
            .Append("PRIMARY KEY (id)) COMMENT = '数值查询演示'");
        await db.Ado.ExecuteCommandAsync(mysql.ToString());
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
        table["businessName"] = "itnum";
        table["className"] = "ItNum";
        table["classComment"] = "数值查询演示";
        table["parentMenuId"] = 1;
        foreach (var column in detail["columns"]!.AsArray().Select(node => node!.AsObject()))
        {
            var name = column["columnName"]!.GetValue<string>();
            var listed = Conditions.TryGetValue(name, out var condition);
            column["listOperation"] = listed;
            if (listed)
            {
                column["listOperationCondition"] = condition;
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
    /// 预览出的 C# 与入库的生成文件一致；不一致时把本轮预览写到运行目录的 codegen-num/（YUDAO_IT_RUN_DIR），核对后覆盖 CodegenNum/。
    /// </summary>
    private static void AssertCheckedIn(Dictionary<string, string> preview)
    {
        Assert.Equal(CsFiles.Order(StringComparer.Ordinal), preview.Keys.Order(StringComparer.Ordinal));
        var dir = Path.Combine(AppContext.BaseDirectory, "CodegenNum");
        var diff = CsFiles.Where(name => !System.IO.File.Exists(Path.Combine(dir, name)) || System.IO.File.ReadAllText(Path.Combine(dir, name)) != preview[name]).ToList();
        if (diff.Count > 0 && Environment.GetEnvironmentVariable("YUDAO_IT_RUN_DIR") is { Length: > 0 } run)
        {
            var target = Path.Combine(run, "codegen-num");
            Directory.CreateDirectory(target);
            foreach (var (name, code) in preview)
            {
                System.IO.File.WriteAllText(Path.Combine(target, name), code, new UTF8Encoding(false));
            }
        }
        Assert.Empty(diff);
    }

    private static string NumberMismatch(string type, string property, string detail, string source = "java.lang.String") =>
        $"400 请求参数不正确:Failed to convert property value of type '{source}' to required type '{type}' for property '{property}'; {detail}";

    /// <summary>
    /// 期望值的来源：绑定（命中之外的 400 文案）取 Java 9be291b8 Spring MVC 实跑（单测的 <c>numeric-query-java-probe.tsv</c>）；命中与空结果按 Java
    /// 生成的 Mapper（eqIfPresent 等的值为 Object、betweenIfPresent 取前两项）与 MyBatis 的参数类型（setBigDecimal、setDouble、setLong、setInt）推断，
    /// Java 的数据库查询没有实跑。非字符串字段的 LIKE 在 Java 生成的 Mapper 里编译不过（likeIfPresent 的值是 String），没有 Java 对照，
    /// 这里断言的是 .NET 的现状：MySQL 隐式转成文本匹配，PostgreSQL 没有数值、日期与 text 的 LIKE 运算符，按系统异常。
    /// </summary>
    [Fact]
    public async Task GeneratedNumericQueriesOnRealController()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        AssertCheckedIn(await ImportAndPreviewAsync(token));

        // 入库的生成代码挂进进程内服务（环境变量沿用 ServerFixture 设好的专用库与 Redis）
        await using var factory = new WebApplicationFactory<Program>().WithWebHostBuilder(builder => builder.ConfigureTestServices(services =>
        {
            services.AddItNum();
            services.AddControllers().AddApplicationPart(typeof(ItNumController).Assembly);
        }));
        using var client = factory.CreateClient();
        Task<JsonElement> CallGeneratedAsync(HttpMethod method, string url, object? json = null) =>
            Http.SendAsync(client, method, "/admin-api/infra/it-num" + url, json, 1, token);

        var first = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new
        {
            name = "数值一",
            qty = 5,
            stock = 1234,
            serial = 100,
            level = 1,
            amount = "12.50",
            price = "12.50",
            cost = "1.0000",
            discount = "10.00",
            fee = "12.50",
            score = "0.5",
            weight = "0.1",
            ratio = "0.25",
            rate = "0.1",
            birthday = "2000-01-02",
            visitTime = "2000-01-02 10:00:00",
        })));
        var second = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new
        {
            name = "数值二",
            qty = 10,
            stock = 5678,
            serial = 200,
            level = 5,
            amount = "13.00",
            price = "99.99",
            cost = "2.5000",
            discount = "20.00",
            fee = "99.99",
            score = "1.5",
            weight = "2.5",
            ratio = "2.5",
            rate = "2.5",
            birthday = "2000-01-03",
            visitTime = "2000-01-03 12:30:00",
        })));
        var names = new Dictionary<long, string> { [first] = "A", [second] = "B" };
        async Task<string> OutcomeAsync(string query)
        {
            var result = await CallGeneratedAsync(HttpMethod.Get, "/page?pageNo=1&pageSize=10&" + query);
            var code = result.GetProperty("code").GetInt32();
            if (code != 0)
            {
                return $"{code} {result.GetProperty("msg").GetString()}";
            }
            var ids = result.GetProperty("data").GetProperty("list").EnumerateArray().Select(row => AdminSeed.AssertJavaLong(row.GetProperty("id")));
            return "[" + string.Join(",", ids.Select(id => names.GetValueOrDefault(id, id.ToString(System.Globalization.CultureInfo.InvariantCulture)))) + "]";
        }

        var mysql = !fixture.IsPostgres;
        (string Query, string Want)[] checks =
        [
            // Integer 大于（表达式）
            ("qty=5", "[B]"), ("qty=10", "[]"), ("qty=abc", NumberMismatch("java.lang.Integer", "qty", "For input string: \"abc\"")),
            // BigDecimal 等于、不等于、不大于（263babb 及之前按字符串参数写原生 SQL）
            ("amount=12.5", "[A]"), ("amount=12.50", "[A]"), ("amount=1.25e1", "[A]"), ("amount=13", "[B]"), ("amount=12.6", "[]"),
            ("amount=%20", "[B,A]"),
            ("amount=abc", NumberMismatch("java.math.BigDecimal", "amount", "Character a is neither a decimal digit number, decimal point, nor \"e\" notation exponential mark.")),
            ("price=12.5", "[B]"), ("price=99.99", "[A]"),
            ("cost=1", "[A]"), ("cost=2.5", "[B,A]"), ("cost=0.5", "[]"),
            // BigDecimal、Integer、Long 的 BETWEEN（Java betweenIfPresent：两端闭区间、只有一端为不小于或不大于；修订前按相等）
            ("discount=10,20", "[B,A]"), ("discount=15,25", "[B]"), ("discount=15", "[B]"), ("discount[1]=15", "[A]"), ("discount=30,40", "[]"),
            ("discount=x", NumberMismatch("java.math.BigDecimal[]", "discount", "Character x is neither a decimal digit number, decimal point, nor \"e\" notation exponential mark.")),
            ("level=1&level=3", "[A]"), ("level=2,5", "[B]"), ("level=3", "[B]"),
            ("level=2.5,7.5", NumberMismatch("java.lang.Integer[]", "level", "For input string: \"2.5,7.5\"")),
            ("serial=100&serial=150", "[A]"), ("serial=150", "[B]"), ("serial=300&serial=400", "[]"),
            ("serial=100,200", NumberMismatch("java.lang.Long[]", "serial", "For input string: \"100,200\"")),
            // Double（MySQL double、float 与 PostgreSQL float8、float4 导入后都是 Double）：不小于、等于、小于（修订前按字符串参数）
            ("score=0.5", "[B,A]"), ("score=1", "[B]"), ("score=2", "[]"), ("score=abc", NumberMismatch("java.lang.Double", "score", "For input string: \"abc\"")),
            ("weight=0.1", "[A]"), ("weight=2.5", "[B]"), ("weight=0.2", "[]"),
            ("ratio=1", "[A]"), ("ratio=0.25", "[]"), ("ratio=3", "[B,A]"),
            // float 列的 0.1 存成单精度近似值，与双精度参数 0.1 不相等（Java 的 setDouble 同样如此）。费率改成 Float 重新生成后（setFloat）
            // MySQL 仍为空、PostgreSQL 命中 A，两库各自与 Java 相同（e9d72ab 独立验收，见 dotnet/AGENTS.md 第 13 节）
            ("rate=2.5", "[B]"), ("rate=0.1", "[]"),
            ("amount=12.5&level=1,1&score=0.5", "[A]"),
            // 十六进制浮点照 Double#valueOf（e9d72ab 及之前 400）
            ("score=0x1p-1", "[B,A]"), ("weight=0x1.4p1", "[B]"), ("ratio=0x1p1", "[A]"),
            ("score=0x10", NumberMismatch("java.lang.Double", "score", "For input string: \"0x10\"")),
            // 超出 .NET decimal 的 BigDecimal 照常查询、按精确值比较（e9d72ab 及之前 400）；期望取自 Java 9be291b8 同驱动两库实跑
            ("amount=100000000000000000000000000000", "[]"), ("amount=0.0000000000000000000000000000001", "[]"),
            ("price=1e400", "[B,A]"), ("price=12.50000000000000000000000000001", "[B,A]"),
            ("cost=-1e400", "[]"), ("cost=1e-400", "[]"), ("cost=2.50000000000000000000000000001", "[B,A]"),
            ("discount=12.50000000000000000000000000001,1e400", "[B]"), ("discount=1e100000", "[]"), ("discount[1]=1e-400", "[]"),
            // 标度 100000：MySQL 照常比较；PostgreSQL 超过 numeric 的 16383 位小数，Java（二进制 numeric）与 .NET（文本 CAST）都是数据库错误
            ("discount[0]=1e-100000", mysql ? "[B,A]" : "500 系统异常"),
            // .NET 的上限：MySQL 不展开超过 100 万个字符的 toPlainString，PostgreSQL 超出 numeric 范围，都按系统异常（已记录的差异）
            ("amount=1e1000000", "500 系统异常"),
            // 非有限 Double：MySQL Connector/J 的 setDouble 拒绝（系统异常），PostgreSQL 照常比较、没有命中（e9d72ab 独立验收的 Java 实跑）
            ("score=NaN", mysql ? "500 系统异常" : "[]"), ("score=Infinity", mysql ? "500 系统异常" : "[]"),
            ("weight=-Infinity", mysql ? "500 系统异常" : "[]"), ("score=1e400", mysql ? "500 系统异常" : "[]"),
            // 非字符串字段的 LIKE（Java 编译缺陷，只断言 .NET 现状）
            ("stock=23", mysql ? "[A]" : "500 系统异常"), ("fee=99", mysql ? "[B]" : "500 系统异常"),
            ("birthday=01-02", mysql ? "[A]" : "500 系统异常"), ("visitTime=12%3A30", mysql ? "[B]" : "500 系统异常"),
        ];
        var failures = new List<string>();
        var outcomes = new List<string>();
        foreach (var (query, want) in checks)
        {
            var got = await OutcomeAsync(query);
            outcomes.Add($"{query} → {got}");
            if (got != want)
            {
                failures.Add($"{query}: {got} ≠ {want}");
            }
        }
        var kind = fixture.IsPostgres ? "postgresql" : "mysql";
        AdminSeed.Evidence($"codegen-num {kind}: ids A={first},B={second}; {checks.Length} 项检查，{failures.Count} 项不符");
        foreach (var line in outcomes)
        {
            AdminSeed.Evidence($"codegen-num {kind}: {line}");
        }
        Assert.Empty(failures);
    }
}
