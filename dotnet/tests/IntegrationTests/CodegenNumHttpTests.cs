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
        ["score_range"] = "BETWEEN",
        ["rate_range"] = "BETWEEN",
        ["c_1"] = "=",
        ["c_price"] = "=",
        ["x_1"] = "=",
    };

    /// <summary>
    /// 管理端改的 javaField（e9d72ab 独立验收的写法）：转成 C# 属性名后 <c>_1</c> 与 <c>x_1</c> 都是 X1、<c>$price</c> 与 price 都是 Price，
    /// 修订前后出现的字段不进 C# 文件，保存成功而库里为 NULL。
    /// </summary>
    private static readonly Dictionary<string, string> JavaFields = new()
    {
        ["c_1"] = "_1",
        ["c_price"] = "$price",
        ["x_1"] = "x_1",
    };

    /// <summary>管理端改的 javaType：float 列导入后为 Double，费率范围改成 Float（Java Float[]，setFloat）。</summary>
    private static readonly Dictionary<string, string> JavaTypes = new() { ["rate_range"] = "Float" };

    /// <summary>别名字段的列与对应的 JSON 名（核对库值与响应值的顺序），price 是未改名、不在更新请求里的对照列。</summary>
    private static readonly string[] AliasColumns = ["c_1", "c_price", "x_1", "price"];

    private static readonly string[] AliasJsonNames = ["_1", "$price", "x_1", "price"];

    /// <summary>详情与分页行的字段，顺序同生成的 RespVO。</summary>
    private static readonly string[] RespFields =
    [
        "id", "name", "qty", "stock", "serial", "level", "amount", "price", "cost", "discount", "fee", "score", "weight", "ratio", "rate",
        "birthday", "visitTime", "scoreRange", "rateRange", "_1", "$price", "x_1", "createTime",
    ];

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
            ("score_range", "double", "float8", "得分范围"),
            ("rate_range", "float", "float4", "费率范围"),
            ("c_1", "int", "int4", "别名一"),
            ("c_price", "decimal(10,2)", "numeric(10,2)", "别名价格"),
            ("x_1", "int", "int4", "别名X1"),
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
        if (fixture.IsSqlServer)
        {
            // 双精度是 float、单精度是 real，其余类型名与 MySQL 相同
            var sql = new StringBuilder($"CREATE TABLE {Table} (id bigint NOT NULL PRIMARY KEY IDENTITY, name nvarchar(64) NOT NULL, ");
            foreach (var column in columns)
            {
                sql.Append(column.Name).Append(' ')
                    .Append(column.MySql switch { "double" => "float", "float" => "real", "datetime" => "datetime2", _ => column.MySql }).Append(" NULL, ");
            }
            sql.Append("creator nvarchar(64) DEFAULT N'' NULL, create_time datetime2 DEFAULT CURRENT_TIMESTAMP NOT NULL, updater nvarchar(64) DEFAULT N'' NULL, ")
                .Append("update_time datetime2 DEFAULT CURRENT_TIMESTAMP NOT NULL, deleted bit DEFAULT 0 NOT NULL, tenant_id bigint DEFAULT 0 NOT NULL); ")
                .Append(AdminSeed.SqlServerComments(Table, "数值查询演示",
                [
                    ("id", "编号"), ("name", "名字"), .. columns.Select(column => (column.Name, column.Comment)), ("creator", "创建者"),
                    ("create_time", "创建时间"), ("updater", "更新者"), ("update_time", "更新时间"), ("deleted", "是否删除"), ("tenant_id", "租户编号"),
                ]));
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
            if (JavaFields.TryGetValue(name, out var javaField))
            {
                column["javaField"] = javaField;
            }
            if (JavaTypes.TryGetValue(name, out var javaType))
            {
                column["javaType"] = javaType;
            }
            else if (fixture.IsSqlServer && column["javaType"]!.GetValue<string>() is "Double" or "Float")
            {
                // SQL Server 的 decimal 导入为 Double，float、real 导入为 Float，改成与其它库相同的 BigDecimal、Double，生成同一份代码
                column["javaType"] = column["javaType"]!.GetValue<string>() == "Double" ? "BigDecimal" : "Double";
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
    /// 期望值的来源按用例组区分，各组注释写明：绑定（命中之外的 400 文案）取 Java 9be291b8 Spring MVC 实跑（单测的 <c>numeric-query-java-probe.tsv</c>）；
    /// 十六进制浮点、超出 .NET decimal 的 BigDecimal、非有限 Double、Double[]/Float[] 的 BETWEEN 与费率的单精度比较取 e9d72ab 独立验收的 Java 9be291b8
    /// MVC 与 JDBC 两库实跑；其余命中与空结果按 Java 生成的 Mapper（eqIfPresent 等的值为 Object、betweenIfPresent 取前两项）与 MyBatis 的参数类型
    /// （setBigDecimal、setDouble、setLong、setInt）推断，这部分 Java 的数据库查询没有实跑。改名字段的参数名按 Spring BeanWrapper 的属性名推断，
    /// 没有 Java 实跑。非字符串字段的 LIKE 在 Java 生成的 Mapper 里编译不过（likeIfPresent 的值是 String），没有 Java 对照，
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

        var first = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new Dictionary<string, object>
        {
            ["name"] = "数值一",
            ["qty"] = 5,
            ["stock"] = 1234,
            ["serial"] = 100,
            ["level"] = 1,
            ["amount"] = "12.50",
            ["price"] = "12.50",
            ["cost"] = "1.0000",
            ["discount"] = "10.00",
            ["fee"] = "12.50",
            ["score"] = "0.5",
            ["weight"] = "0.1",
            ["ratio"] = "0.25",
            ["rate"] = "0.1",
            ["birthday"] = "2000-01-02",
            ["visitTime"] = "2000-01-02 10:00:00",
            ["scoreRange"] = "0.5",
            ["rateRange"] = "0.1",
            ["_1"] = 11,
            ["$price"] = "7.25",
            ["x_1"] = 21,
        })));
        var second = AdminSeed.AssertJavaLong(Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Post, "/create", new Dictionary<string, object>
        {
            ["name"] = "数值二",
            ["qty"] = 10,
            ["stock"] = 5678,
            ["serial"] = 200,
            ["level"] = 5,
            ["amount"] = "13.00",
            ["price"] = "99.99",
            ["cost"] = "2.5000",
            ["discount"] = "20.00",
            ["fee"] = "99.99",
            ["score"] = "1.5",
            ["weight"] = "2.5",
            ["ratio"] = "2.5",
            ["rate"] = "2.5",
            ["birthday"] = "2000-01-03",
            ["visitTime"] = "2000-01-03 12:30:00",
            ["scoreRange"] = "1.5",
            ["rateRange"] = "2.5",
        })));
        var exported = await Http.GetExcelAsync(client, "/admin-api/infra/it-num/export-excel?pageSize=1", token);
        Assert.Equal(2, exported.Count);
        var firstRow = Assert.Single(exported, row => row.GetLong("编号") == first);
        Assert.Equal("7.25", firstRow.GetString("别名价格"));
        Assert.Equal(5L, firstRow.GetLong("数量"));

        var names = new Dictionary<long, string> { [first] = "A", [second] = "B" };
        var failures = new List<string>();
        var kind = fixture.Db.Dialect.ToString();

        // javaField 转属性名后重名的三个字段：真实列值、详情与分页的字段集合与值，创建与更新都核对（修订前创建、更新返回成功而列为 NULL，
        // 详情里没有这三个字段）
        var text = fixture.IsPostgres ? "TEXT" : fixture.IsSqlServer ? "VARCHAR(40)" : "CHAR";
        async Task<string> StoredAliasAsync(long id) =>
            await fixture.Db.Create().Ado.GetStringAsync(
                "SELECT CONCAT(" + string.Join(", '|', ", AliasColumns.Select(column => $"COALESCE(CAST({column} AS {text}), 'NULL')"))
                + ") FROM it_codegen_num WHERE id = @id", new { id });
        async Task<string> DetailAliasAsync(long id)
        {
            var data = Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, $"/get?id={id}"));
            var keys = data.EnumerateObject().Select(property => property.Name).ToList();
            if (!keys.SequenceEqual(RespFields))
            {
                failures.Add($"get {id} 字段：{string.Join(",", keys)}");
            }
            return string.Join("|", AliasJsonNames.Select(name => data.TryGetProperty(name, out var value) ? value.GetRawText() : "缺"));
        }
        void Expect(string label, string got, string want)
        {
            AdminSeed.Evidence($"codegen-num {kind}: {label} → {got}");
            if (got != want)
            {
                failures.Add($"{label}: {got} ≠ {want}");
            }
        }
        Expect("A 创建后库值 c_1|c_price|x_1|price", await StoredAliasAsync(first), "11|7.25|21|12.50");
        Expect("A 创建后详情 _1|$price|x_1|price", await DetailAliasAsync(first), "11|7.25|21|12.50");
        Expect("B 创建后库值（别名字段未传）", await StoredAliasAsync(second), "NULL|NULL|NULL|99.99");
        Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Put, "/update", new Dictionary<string, object>
        {
            ["id"] = first,
            ["name"] = "数值一",
            ["_1"] = 31,
            ["$price"] = "9.75",
            ["x_1"] = 41,
        }));
        Expect("A 更新后库值（price 未传不变）", await StoredAliasAsync(first), "31|9.75|41|12.50");
        Expect("A 更新后详情", await DetailAliasAsync(first), "31|9.75|41|12.50");
        var pageRow = Http.AssertSuccess(await CallGeneratedAsync(HttpMethod.Get, "/page?pageNo=1&pageSize=10&name=" + Uri.EscapeDataString("数值一"))).GetProperty("list")[0];
        Expect("分页行字段", string.Join(",", pageRow.EnumerateObject().Select(property => property.Name)), string.Join(",", RespFields));
        async Task<string> OutcomeAsync(string query)
        {
            // 方括号要编码，未编码的会被请求防火墙拒绝（同 Tomcat）
            var encoded = query.Replace("[", "%5B", StringComparison.Ordinal).Replace("]", "%5D", StringComparison.Ordinal);
            var result = await CallGeneratedAsync(HttpMethod.Get, "/page?pageNo=1&pageSize=10&" + encoded);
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
            // Double[]、Float[] 的 BETWEEN（scoreRange、rateRange 的行值同 e9d72ab 独立验收的 score、rate：A=0.5/0.1，B=1.5/2.5）。期望取自该验收
            // 的 Java 9be291b8 MVC 与 JDBC 两库实跑（responses-by-query.json 的 20 项，字段名换成本表的）：同一下标出现多次时 Spring 先转第一个值，
            // 失败回退逗号连接的整串（来源类型 String[]）；e9d72ab .NET 只转第一个、文案为 String 与第一个值（01c3f95 修订）
            ("scoreRange=0.5,1.5", "[B,A]"), ("scoreRange=1.5,1.5", "[B]"), ("scoreRange[1]=0.5", "[A]"), ("scoreRange=3,5", "[]"),
            ("scoreRange[0]=1.5&scoreRange[0]=0.5", "[B]"),
            ("scoreRange[0]=bad&scoreRange[0]=0.5",
                NumberMismatch("java.lang.Double", "scoreRange[0]", "For input string: \"bad,0.5\"", "java.lang.String[]")),
            ("scoreRange[0]=0.5&scoreRange[0]=bad", "[B,A]"), ("scoreRange[0]=&scoreRange[0]=1.5", "[B,A]"),
            ("scoreRange[1]=bad", NumberMismatch("java.lang.Double", "scoreRange[1]", "For input string: \"bad\"")),
            ("scoreRange[]=0.5&scoreRange[1]=1.5", "[B,A]"),
            ("rateRange=0.1,2.5", "[B,A]"), ("rateRange=2.5,2.5", "[B]"), ("rateRange[1]=0.1", mysql ? "[]" : "[A]"), ("rateRange=3,5", "[]"),
            ("rateRange[0]=2.5&rateRange[0]=0.1", "[B]"),
            ("rateRange[0]=bad&rateRange[0]=0.1",
                NumberMismatch("java.lang.Float", "rateRange[0]", "For input string: \"bad,0.1\"", "java.lang.String[]")),
            ("rateRange[0]=0.1&rateRange[0]=bad", "[B,A]"), ("rateRange[0]=&rateRange[0]=2.5", "[B,A]"),
            ("rateRange[1]=bad", NumberMismatch("java.lang.Float", "rateRange[1]", "For input string: \"bad\"")),
            ("rateRange[]=0.1&rateRange[1]=2.5", "[B,A]"),
            // 首项只有空白：没有 Java 实跑，按 Spring 的规则推断（NumberUtils.parseNumber 去掉全部空白后为空串而失败，回退整串 " ,1.5" 去空白后报错）
            ("scoreRange[0]=%20&scoreRange[0]=1.5",
                NumberMismatch("java.lang.Double", "scoreRange[0]", "For input string: \",1.5\"", "java.lang.String[]")),
            // 改名字段按 javaField 绑定（Spring BeanWrapper 的属性名，33144e8 评审 R1-GLM-01：修订前按 C# 属性名 X1、Price2、X12 绑定，外部名不过滤）。
            // A 更新后为 31、9.75、41，B 的三列为 NULL；C# 属性名不是 Java 属性，传了也不过滤
            ("_1=31", "[A]"), ("_1=99", "[]"), ("%24price=9.75", "[A]"), ("%24price=18.33", "[]"), ("x_1=41", "[A]"), ("x_1=99", "[]"),
            ("x1=99", "[B,A]"), ("price2=18.33", "[B,A]"), ("x12=99", "[B,A]"),
            ("_1=abc", NumberMismatch("java.lang.Integer", "_1", "For input string: \"abc\"")),
        ];
        // SQL Server 与上面 MySQL 一栏不同的结果，只断言 .NET 现状，没有 Java 实跑：decimal 字面量最多 38 位，超出由数据库报错；
        // 单精度参数与 real 列按单精度比较。日期列的 LIKE 由数据库隐式转成文本，结果与 MySQL 相同
        var sqlServerWants = new Dictionary<string, string>
        {
            ["price=1e400"] = "500 系统异常",
            ["cost=-1e400"] = "500 系统异常",
            ["cost=1e-400"] = "500 系统异常",
            ["discount=12.50000000000000000000000000001,1e400"] = "500 系统异常",
            ["discount=1e100000"] = "500 系统异常",
            ["discount[1]=1e-400"] = "500 系统异常",
            ["discount[0]=1e-100000"] = "500 系统异常",
            ["rateRange[1]=0.1"] = "[A]",
        };
        var outcomes = new List<string>();
        foreach (var (query, commonWant) in checks)
        {
            var want = fixture.IsSqlServer ? sqlServerWants.GetValueOrDefault(query, commonWant) : commonWant;
            var got = await OutcomeAsync(query);
            outcomes.Add($"{query} → {got}");
            if (got != want)
            {
                failures.Add($"{query}: {got} ≠ {want}");
            }
        }
        // 核对实际下发的 SQL（33144e8 评审 R1-GLM-01 要求）：三个外部名同时传入时，分页查询按物理列 c_1、c_price、x_1 带上这三个值
        var dbFactory = factory.Services.GetRequiredService<Yudao.Framework.Db.DbFactory>();
        var statements = new System.Collections.Concurrent.ConcurrentQueue<string>();
        dbFactory.SqlObserver = (sql, parameters) => statements.Enqueue(
            sql + " -- " + string.Join(", ", parameters.Select(parameter => $"{parameter.ParameterName}={parameter.Value}")));
        string aliasOutcome;
        try
        {
            aliasOutcome = await OutcomeAsync("_1=31&%24price=9.75&x_1=41");
        }
        finally
        {
            dbFactory.SqlObserver = null;
        }
        Expect("三个外部名同时过滤", aliasOutcome, "[A]");
        var pageSql = statements.Where(sql => sql.Contains(Table, StringComparison.OrdinalIgnoreCase)).ToList();
        foreach (var sql in pageSql)
        {
            AdminSeed.Evidence($"codegen-num {kind}: 实际 SQL {sql}");
        }
        var (open, close) = fixture.IsPostgres ? ("\"", "\"") : fixture.IsSqlServer ? ("[", "]") : ("`", "`");
        var filtered = pageSql.Where(sql => AliasColumns.Take(3).All(column => sql.Contains(open + column + close, StringComparison.Ordinal))).ToList();
        Expect("实际 SQL 按三个物理列过滤（count 与分页两条）", filtered.Count.ToString(System.Globalization.CultureInfo.InvariantCulture), "2");
        foreach (var value in new[] { "=31", "=9.75", "=41" })
        {
            Expect($"实际 SQL 参数含 {value}", filtered.All(sql => sql.Contains(value, StringComparison.Ordinal)).ToString(), "True");
        }

        AdminSeed.Evidence($"codegen-num {kind}: ids A={first},B={second}; {checks.Length} 项检查，{failures.Count} 项不符");
        foreach (var line in outcomes)
        {
            AdminSeed.Evidence($"codegen-num {kind}: {line}");
        }
        Assert.Empty(failures);
    }
}
