using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Module.Infra.Codegen;
using Yudao.Module.Infra.Codegen.Engine;
using Yudao.Module.Infra.Codegen.Meta;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.UnitTests.Codegen;

/// <summary>
/// 代码生成的 Java 对照：夹具与基准同 Go <c>internal/infra/codegen/testdata</c>（Java 9be291b8 CodegenEngine 对夹具实跑，保留 sql/sql.sql 与
/// Vue 文件的 SHA-256）；命名、类型映射的期望来自 hutool 5.8.48、MyBatis Plus 3.5.18.1、pgjdbc 42.7.14 的实际结果（与 Go 同一组用例）。
/// </summary>
public class CodegenTests
{
    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    private sealed record FixtureCase(string Name, string? DbType, CodegenTableDO Table, List<CodegenColumnDO> Columns);

    private sealed record GoldenCase(string Case, bool Error, List<string[]> Files);

    private static (List<FixtureCase> Fixtures, Dictionary<string, GoldenCase> Golden) Load(string goldenFile = "golden.json")
    {
        var dir = Path.Combine(AppContext.BaseDirectory, "Codegen", "testdata");
        using var fixtures = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(dir, "fixtures.json")));
        using var golden = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(dir, goldenFile)));
        var cases = fixtures.RootElement.GetProperty("cases").Deserialize<List<FixtureCase>>(Json)!;
        var expected = golden.RootElement.GetProperty("cases").Deserialize<List<GoldenCase>>(Json)!;
        Assert.Equal(expected.Count, cases.Count);
        Assert.True(cases.Count >= 50, $"夹具只有 {cases.Count} 个");
        return (cases, expected.ToDictionary(item => item.Case, StringComparer.Ordinal));
    }

    private static string DbTypeOf(FixtureCase c) => c.DbType ?? "MYSQL";

    /// <summary>
    /// sql/sql.sql 与 Vue3 Element Plus、Vben2 的前端文件与 Java 实跑逐字节一致，Java 报错的夹具同样报错。设置 CODEGEN_DUMP 时把每个夹具生成的全部
    /// 文件写到该目录下（scripts/codegen-check.sh 用来编译检查生成的 C#）。
    /// </summary>
    [Theory]
    [InlineData(20, "golden.json")]
    [InlineData(30, "vben2-golden.json")]
    public void ExecuteMatchesJava(int frontType, string goldenFile)
    {
        var (fixtures, golden) = Load(goldenFile);
        var dump = frontType == 20 ? Environment.GetEnvironmentVariable("CODEGEN_DUMP") : null;
        var failures = new List<string>();
        var compared = 0;
        for (var index = 0; index < fixtures.Count; index++)
        {
            var c = fixtures[index];
            c.Table.FrontType = frontType;
            var want = golden[c.Name];
            List<CodegenFile> files;
            try
            {
                files = CodegenEngine.Execute(DbTypeOf(c), c.Table, c.Columns);
            }
#pragma warning disable CA1031 // 记下每个夹具的结果后统一断言
            catch (Exception e) when (want.Error)
#pragma warning restore CA1031
            {
                _ = e;
                continue;
            }
            if (want.Error)
            {
                failures.Add($"{c.Name}：Java 报错，.NET 没有报错");
                continue;
            }
            var got = new List<string[]>();
            foreach (var file in files)
            {
                if (!string.IsNullOrEmpty(dump))
                {
                    var target = Path.Combine(dump, $"c{index:00}", file.Path);
                    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                    System.IO.File.WriteAllText(target, file.Code, new UTF8Encoding(false));
                }
                if (file.Path == "sql/sql.sql" || file.Path.StartsWith("yudao-ui-", StringComparison.Ordinal))
                {
                    got.Add([file.Path, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(file.Code)))]);
                }
            }
            if (got.Count != want.Files.Count)
            {
                failures.Add($"{c.Name}：文件 {string.Join(", ", got.Select(item => item[0]))}，Java {string.Join(", ", want.Files.Select(item => item[0]))}");
                continue;
            }
            for (var i = 0; i < got.Count; i++)
            {
                if (!got[i].SequenceEqual(want.Files[i]))
                {
                    failures.Add($"{c.Name}：第 {i} 个文件 {string.Join(" ", got[i])}，Java {string.Join(" ", want.Files[i])}");
                }
            }
            compared += got.Count;
        }
        Assert.Empty(failures);
        Assert.True(compared >= 200, $"只对照了 {compared} 个文件");
        if (!string.IsNullOrEmpty(dump))
        {
            // Java 基准夹具没有 LocalDate 字段，另把 one 的 birthday 改成原生 DATE 一并交给 codegen-check 编译：一份 BETWEEN，
            // 一份 birthday 相等、createTime 不小于（日期与日期时间的非 BETWEEN 条件）
            var (table, columns) = LocalDateVariant(fixtures);
            var (scalarTable, scalarColumns) = LocalDateVariant(fixtures);
            scalarColumns.Single(column => column.JavaField == "birthday").ListOperationCondition = "=";
            var createTime = scalarColumns.Single(column => column.JavaField == "createTime");
            createTime.ListOperation = true;
            createTime.ListOperationCondition = ">=";
            // 第三份：javaField 转属性名后重名的字段（AliasVariant）
            var (aliasTable, aliasColumns) = AliasVariant(fixtures);
            foreach (var (offset, files) in new[]
                     {
                         (0, CodegenEngine.Execute("MYSQL", table, columns)), (1, CodegenEngine.Execute("MYSQL", scalarTable, scalarColumns)),
                         (2, CodegenEngine.Execute("MYSQL", aliasTable, aliasColumns)),
                     })
            {
                foreach (var file in files)
                {
                    var target = Path.Combine(dump, $"c{fixtures.Count + offset:00}", file.Path);
                    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                    System.IO.File.WriteAllText(target, file.Code, new UTF8Encoding(false));
                }
            }
        }
    }

    /// <summary>夹具 one 的 birthday 改为 PostgreSQL / MySQL 原生 DATE（javaType LocalDate），其余不变。</summary>
    private static (CodegenTableDO Table, List<CodegenColumnDO> Columns) LocalDateVariant(List<FixtureCase> fixtures)
    {
        var one = fixtures.Single(c => c.Name == "one");
        var columns = JsonSerializer.Deserialize<List<CodegenColumnDO>>(JsonSerializer.Serialize(one.Columns, Json), Json)!;
        var birthday = columns.Single(column => column.JavaField == "birthday");
        birthday.DataType = "DATE";
        birthday.JavaType = "LocalDate";
        birthday.Nullable = true;
        return (one.Table, columns);
    }

    /// <summary>
    /// 夹具 one 在 price 之后加 6 个整数字段（复制 price），javaField 转属性名后与已有字段、固定成员重名或没有 ASCII 字母数字：
    /// (javaField, 列名, 期望属性名)。x_1 用 BETWEEN，检查范围变量也按改后的属性名。
    /// </summary>
    private static readonly (string JavaField, string Column, string Property)[] AliasFields =
    [
        ("_1", "c_1", "X1"), ("$price", "c_price", "Price2"), ("x_1", "x_1", "X12"), ("creator_", "creator_x", "Creator2"),
        ("of", "of_col", "Of2"), ("名字", "c_name_cn", "Field"),
    ];

    private static (CodegenTableDO Table, List<CodegenColumnDO> Columns) AliasVariant(List<FixtureCase> fixtures)
    {
        var one = fixtures.Single(c => c.Name == "one");
        var columns = JsonSerializer.Deserialize<List<CodegenColumnDO>>(JsonSerializer.Serialize(one.Columns, Json), Json)!;
        var price = columns.FindIndex(column => column.JavaField == "price");
        for (var i = 0; i < AliasFields.Length; i++)
        {
            var copy = JsonSerializer.Deserialize<CodegenColumnDO>(JsonSerializer.Serialize(columns[price], Json), Json)!;
            copy.JavaField = AliasFields[i].JavaField;
            copy.ColumnName = AliasFields[i].Column;
            copy.ColumnComment = "别名" + i.ToString(System.Globalization.CultureInfo.InvariantCulture);
            if (copy.JavaField == "x_1")
            {
                copy.ListOperationCondition = "BETWEEN";
            }
            columns.Insert(price + 1 + i, copy);
        }
        return (one.Table, columns);
    }

    /// <summary>
    /// 不同的 javaField 转属性名后重名（_1 与 x_1 都是 X1、$price 与 price 都是 Price、与 BaseDO、Of 重名）或没有 ASCII 字母数字时，
    /// 每个字段仍有唯一的 C# 属性（后出现的加序号），JSON 名是原 javaField、列是原列名，保存、更新、响应、查询都带上（修订前这些字段不进 C# 文件，
    /// 请求里的值被丢弃、库里为 NULL）。
    /// </summary>
    [Fact]
    public void DistinctJavaFieldsGetDistinctProperties()
    {
        Assert.Equal(["X1", "Price", "X1", "Creator", "Of", "Field"], AliasFields.Select(field => CodegenCsContext.PropertyName(field.JavaField)));
        var (fixtures, _) = Load();
        var (table, columns) = AliasVariant(fixtures);
        var files = CodegenEngine.Execute("MYSQL", table, columns).ToDictionary(file => Path.GetFileName(file.Path), file => file.Code);
        var model = files["Demo01ContactDO.cs"];
        var dtos = files["Demo01ContactDtos.cs"];
        var service = files["Demo01ContactService.cs"];
        var declared = System.Text.RegularExpressions.Regex.Matches(model, @"public \S+ (\w+) \{ get; set; \}").Select(m => m.Groups[1].Value).ToList();
        Assert.Equal(declared.Count, declared.Distinct(StringComparer.Ordinal).Count());
        Assert.Contains("Price", declared);
        foreach (var (javaField, column, property) in AliasFields)
        {
            Assert.Contains(property, declared);
            Assert.Contains($"ColumnName = \"{column}\"", model, StringComparison.Ordinal);
            Assert.Contains($"[JsonPropertyName(\"{javaField}\")]\n    public int? {property} {{ get; set; }}", dtos, StringComparison.Ordinal);
            Assert.Contains($"[JsonPropertyName(\"{javaField}\")]\n    public int? {property} {{ get; init; }}", dtos, StringComparison.Ordinal);
            Assert.Contains($"        {property} = row.{property},\n", dtos, StringComparison.Ordinal);
            Assert.Contains($"            {property} = request.{property},\n", service, StringComparison.Ordinal);
            Assert.Contains($"request.{property}", service[service.IndexOf("Task Update", StringComparison.Ordinal)..], StringComparison.Ordinal);
        }
        Assert.Contains("var x12Begin = ", service, StringComparison.Ordinal);
        Assert.Contains("[JsonPropertyName(\"x_1\")]\n    public int?[]? X12 { get; set; }", dtos, StringComparison.Ordinal);
    }

    /// <summary>
    /// LocalDate 字段：DO 仍按 DateTime 读写库；保存请求与响应为 DateOnly，响应经 JsonWire 输出 Java LocalDateSerializer 的
    /// [年,月,日]；BETWEEN 范围的请求为 <c>DateOnly?[]?</c>（Java <c>LocalDate[]</c>），两端换成当日零点。LocalDateTime 字段（createTime）不变。
    /// </summary>
    [Fact]
    public void LocalDateColumn()
    {
        var (fixtures, _) = Load();
        var (table, columns) = LocalDateVariant(fixtures);
        Assert.Equal("BETWEEN", columns.Single(column => column.JavaField == "birthday").ListOperationCondition);
        var files = CodegenEngine.Execute("MYSQL", table, columns).ToDictionary(file => Path.GetFileName(file.Path), file => file.Code);
        var model = files["Demo01ContactDO.cs"];
        var dtos = files["Demo01ContactDtos.cs"];
        var service = files["Demo01ContactService.cs"];
        Assert.Contains("public DateTime? Birthday { get; set; }", model, StringComparison.Ordinal);
        Assert.Contains("public DateOnly? Birthday { get; set; }", dtos, StringComparison.Ordinal);
        Assert.Contains("public DateOnly?[]? Birthday { get; set; }", dtos, StringComparison.Ordinal);
        Assert.Contains("public DateOnly? Birthday { get; init; }", dtos, StringComparison.Ordinal);
        Assert.Contains("Birthday = row.Birthday.HasValue ? DateOnly.FromDateTime(row.Birthday.Value) : null,", dtos, StringComparison.Ordinal);
        Assert.Contains("public DateTime CreateTime { get; init; }", dtos, StringComparison.Ordinal);
        Assert.Contains("Birthday = request.Birthday?.ToDateTime(TimeOnly.MinValue),", service, StringComparison.Ordinal);
        Assert.Contains("var date", service, StringComparison.Ordinal);
        Assert.Contains("birthdayRange[0]?.ToDateTime(TimeOnly.MinValue) : null;", service, StringComparison.Ordinal);
        Assert.Contains("createTimeRange[0] : null;", service, StringComparison.Ordinal);
    }

    /// <summary>
    /// LocalDate、LocalDateTime 的非 BETWEEN 条件（Java pageReqVO.vm 的不带注解字段）：日期请求为 <c>DateOnly?</c>、换成当日零点后按表达式比较，
    /// 日期时间请求为 <c>DateTime?</c>、按表达式比较；都不再写成 MySQL 原生 SQL（修订前为 string 与反引号列名，PostgreSQL 报 42601）。
    /// </summary>
    [Theory]
    [InlineData("=", "==")]
    [InlineData("!=", "!=")]
    [InlineData(">=", ">=")]
    [InlineData("<", "<")]
    public void LocalDateAndTimeScalarConditions(string condition, string op)
    {
        var (fixtures, _) = Load();
        var (table, columns) = LocalDateVariant(fixtures);
        columns.Single(column => column.JavaField == "birthday").ListOperationCondition = condition;
        var createTime = columns.Single(column => column.JavaField == "createTime");
        createTime.ListOperation = true;
        createTime.ListOperationCondition = condition;
        var files = CodegenEngine.Execute("MYSQL", table, columns).ToDictionary(file => Path.GetFileName(file.Path), file => file.Code);
        var dtos = files["Demo01ContactDtos.cs"];
        var service = files["Demo01ContactService.cs"];
        Assert.DoesNotContain("[]? Birthday", dtos, StringComparison.Ordinal);
        // 日期标量带 [JavaSchema]：Java pageReqVO.vm 的字段带 @Schema，转换失败文案的目标类型前列出它（33144e8 评审 R1-GLM-03）
        Assert.Contains("    [JavaSchema]\n    public DateTime? CreateTime { get; set; }", dtos, StringComparison.Ordinal);
        Assert.Contains("    [JavaSchema]\n    public DateOnly? Birthday { get; set; }", dtos, StringComparison.Ordinal);
        Assert.Contains("using Yudao.Framework.Web.Binding;\n", dtos, StringComparison.Ordinal);
        Assert.Contains("        var birthdayValue = request.Birthday?.ToDateTime(TimeOnly.MinValue);\n", service, StringComparison.Ordinal);
        Assert.Contains($".WhereIF(birthdayValue is not null, it => it.Birthday {op} birthdayValue)", service, StringComparison.Ordinal);
        Assert.Contains($".WhereIF(request.CreateTime is not null, it => it.CreateTime {op} request.CreateTime)", service, StringComparison.Ordinal);
        Assert.DoesNotContain("birthdayRange", service, StringComparison.Ordinal);
    }

    /// <summary>原生 SQL 片段的列名按运行时的库加引号（<c>db.QuoteName</c>），生成的 C# 里不出现 MySQL 反引号。</summary>
    [Fact]
    public void RawConditionsQuoteByRuntimeDialect()
    {
        var (fixtures, golden) = Load();
        var raw = 0;
        var jsonQueries = 0;
        foreach (var c in fixtures.Where(c => !golden[c.Name].Error))
        {
            foreach (var file in CodegenEngine.Execute(DbTypeOf(c), c.Table, c.Columns).Where(file => file.Path.EndsWith("Service.cs", StringComparison.Ordinal)))
            {
                Assert.DoesNotContain("`", file.Code, StringComparison.Ordinal);
                raw += file.Code.Contains("db.QuoteName(", StringComparison.Ordinal) ? 1 : 0;
                if (file.Code.Contains("JsonArrayContains(string name", StringComparison.Ordinal))
                {
                    // SQL Server 的 LIKE 把 [ 当作字符组：等值比较可以带它，LIKE 模式不能。
                    jsonQueries++;
                    Assert.Contains("\"_\" + element + \",%\"", file.Code, StringComparison.Ordinal);
                    Assert.DoesNotContain("\"[\" + element + \",%\"", file.Code, StringComparison.Ordinal);
                }
            }
        }
        Assert.True(raw > 0, "夹具里没有原生 SQL 条件");
        Assert.True(jsonQueries > 0, "夹具里没有 JSON 数组条件");
    }

    /// <summary>后端文件在前、按 C# 五个文件 + SQL + Vue 的顺序；路径按模块与业务名放在本仓库 dotnet/src 下。</summary>
    [Fact]
    public void ExecuteFileLayout()
    {
        var (fixtures, _) = Load();
        var one = fixtures.Single(c => c.Name == "one");
        var paths = CodegenEngine.Execute("MYSQL", one.Table, one.Columns).Select(file => file.Path).ToList();
        const string Dir = "dotnet/src/Infra/Demo01contact/";
        Assert.Equal(
        [
            Dir + "Demo01ContactDO.cs", Dir + "Demo01ContactDtos.cs", Dir + "Demo01ContactService.cs", Dir + "Demo01ContactController.cs",
            Dir + "Demo01ContactErrorCodes.cs", "sql/sql.sql",
        ], paths.Take(6));
        Assert.Equal(9, paths.Count);
        Assert.All(paths.Skip(6), path => Assert.StartsWith("yudao-ui-admin-vue3/src/", path, StringComparison.Ordinal));
    }

    private sealed record MasterCase(string Name, int TemplateType, string Master, List<SubCase> Subs, BlankField? Blank);
    private sealed record SubCase(string Case, string ClassName, bool Many);
    private sealed record BlankField(string Pick, Dictionary<string, bool> Flags);

    /// <summary>把 master-fixtures.json 的主表和子表引用展开为独立的表和字段，避免不同用例共用可变对象。</summary>
    private static FixtureCase ExpandTable(JsonElement source, int template, long id)
    {
        var fixture = source.Deserialize<FixtureCase>(Json)!;
        fixture.Table.Id = id;
        fixture.Table.TemplateType = template;
        fixture.Table.FrontType = CodegenBuilder.FrontTypeVue3ElementPlus;
        foreach (var column in fixture.Columns)
        {
            column.TableId = id;
        }
        return fixture;
    }

    /// <summary>Java 9be291b 主子表普通、ERP、内嵌三种模板，逐项比较 SQL、Vue 文件路径和 SHA-256。</summary>
    [Fact]
    public void ExecuteMasterMatchesJava()
    {
        var dir = Path.Combine(AppContext.BaseDirectory, "Codegen", "testdata");
        using var singles = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(dir, "fixtures.json")));
        using var masters = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(dir, "master-fixtures.json")));
        using var golden = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(dir, "master-golden.json")));
        var sources = singles.RootElement.GetProperty("cases").EnumerateArray().ToDictionary(row => row.GetProperty("name").GetString()!, StringComparer.Ordinal);
        var cases = masters.RootElement.GetProperty("cases").Deserialize<List<MasterCase>>(Json)!;
        var expected = golden.RootElement.GetProperty("cases").Deserialize<List<GoldenCase>>(Json)!.ToDictionary(row => row.Case, StringComparer.Ordinal);
        Assert.Equal(expected.Count, cases.Count);
        var compared = 0;
        var dump = Environment.GetEnvironmentVariable("CODEGEN_DUMP");
        var differences = new List<string>();
        for (var index = 0; index < cases.Count; index++)
        {
            var item = cases[index];
            var master = ExpandTable(sources[item.Master], item.TemplateType, 9000);
            var subs = new List<CodegenTableDO>();
            var columns = new List<IReadOnlyList<CodegenColumnDO>>();
            foreach (var sub in item.Subs)
            {
                var child = ExpandTable(sources[sub.Case], CodegenBuilder.TemplateSub, 9100 + subs.Count);
                child.Table.ClassName = sub.ClassName;
                child.Table.MasterTableId = master.Table.Id;
                child.Table.ParentMenuId = master.Table.ParentMenuId;
                child.Table.SubJoinMany = sub.Many;
                var join = child.Columns.First(c => !c.PrimaryKey && c.JavaField.Length > 0);
                child.Table.SubJoinColumnId = join.Id;
                if (subs.Count == 0 && item.Blank is { } blank)
                {
                    var target = blank.Pick == "join" ? join : child.Columns.First(c => !c.PrimaryKey && c.Id != join.Id);
                    target.JavaField = "";
                    foreach (var (key, value) in blank.Flags)
                    {
                        typeof(CodegenColumnDO).GetProperty(CodegenNaming.UpperFirst(key))!.SetValue(target, value);
                    }
                }
                subs.Add(child.Table);
                columns.Add(child.Columns);
            }
            List<CodegenFile> Generate() => CodegenEngine.Execute("MYSQL", master.Table, master.Columns, subs, columns);
            var want = expected[item.Name];
            if (want.Error)
            {
                var error = Assert.Throws<InvalidOperationException>(Generate);
                Assert.Contains("Java 属性名为空", error.Message, StringComparison.Ordinal);
                continue;
            }
            var files = Generate();
            if (item.Name == "master-normal")
            {
                // 公共 HTTP 用例把子表主键本身设为关联列。先写入主表编号，再判断子表应新增还是更新。
                for (var subIndex = 0; subIndex < subs.Count; subIndex++)
                {
                    subs[subIndex].SubJoinColumnId = columns[subIndex].Single(c => c.PrimaryKey).Id;
                }
                var sharedKeyFiles = Generate();
                var sharedKeyService = sharedKeyFiles.Single(file => file.Path.EndsWith("Service.cs", StringComparison.Ordinal)).Code;
                Assert.Contains("child.Id = id;", sharedKeyService, StringComparison.Ordinal);
                Assert.Contains("children.Id = id;", sharedKeyService, StringComparison.Ordinal);
                if (!string.IsNullOrEmpty(dump))
                {
                    foreach (var file in sharedKeyFiles)
                    {
                        var target = Path.Combine(dump, "cshared", file.Path);
                        Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                        System.IO.File.WriteAllText(target, file.Code, new UTF8Encoding(false));
                    }
                }
            }
            if (item.Name is "master-normal" or "master-inner" or "master-erp")
            {
                var controller = files.Single(file => file.Path.EndsWith("Controller.cs", StringComparison.Ordinal)).Code;
                var service = files.Single(file => file.Path.EndsWith("Service.cs", StringComparison.Ordinal)).Code;
                Assert.Contains("TenantQueryable<DemoCourseDO>(tenant)", service, StringComparison.Ordinal);
                Assert.Contains("request.PageSize = PageParam.PageSizeNone;", controller, StringComparison.Ordinal);
                Assert.Contains("ExcelColumn.LongText<Demo01ContactRespVO>", controller, StringComparison.Ordinal);
                Assert.Equal(Regex.Count(controller, @"^    \[Http", RegexOptions.Multiline), Regex.Count(controller, @"^    \[EndpointSummary\("".+""\)\]$", RegexOptions.Multiline));
                Assert.Contains($"[Tags(\"管理后台 - {master.Table.ClassComment}\")]", controller, StringComparison.Ordinal);
                if (item.Name == "master-erp")
                {
                    Assert.Contains("[HttpGet(\"demo-course/page\")]\n    [PreAuthorize(\"infra:demo01-contact:query\")]", controller, StringComparison.Ordinal);
                    Assert.Contains("[HttpPost(\"demo-course/create\")]\n    [PreAuthorize(\"infra:demo01-contact:create\")]", controller, StringComparison.Ordinal);
                    Assert.Contains("InfraDemoGradeExists", service, StringComparison.Ordinal);
                    // 一对一查重同 Java selectOne：取两行，多行按系统异常；关联字段为 null 时没有匹配行
                    Assert.Contains("if (row.F0 is not null && (await db.TenantQueryable<InfraDemoGradeDO>(tenant)\n"
                        + "            .Where(it => it.F0 == row.F0).Take(2).ToListAsync().ConfigureAwait(false)).SingleOrDefault() is not null)", service, StringComparison.Ordinal);
                }
                else
                {
                    Assert.Contains("[HttpGet(\"demo-course/list-by-f0-id\")]\n    [PreAuthorize(\"infra:demo01-contact:query\")]", controller, StringComparison.Ordinal);
                    Assert.Contains("[HttpGet(\"infra-demo-grade/get-by-f0\")]", controller, StringComparison.Ordinal);
                    Assert.Contains("dbFactory.InTransactionAsync(db => UpdateDemo01ContactAsync", service, StringComparison.Ordinal);
                    Assert.Contains("SaveDemoCourseAsync(db, tenant, operatorId, id, request.DemoCourses)", service, StringComparison.Ordinal);
                }
            }
            var actual = files.Where(file => file.Path == "sql/sql.sql" || file.Path.StartsWith("yudao-ui-", StringComparison.Ordinal))
                .Select(file => new[] { file.Path, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(file.Code))) }).ToList();
            if (!string.IsNullOrEmpty(dump))
            {
                foreach (var file in files)
                {
                    var target = Path.Combine(dump, $"cm{index:00}", file.Path);
                    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                    System.IO.File.WriteAllText(target, file.Code, new UTF8Encoding(false));
                }
            }
            Assert.Equal(want.Files.Count, actual.Count);
            for (var i = 0; i < actual.Count; i++)
            {
                if (!want.Files[i].SequenceEqual(actual[i]))
                {
                    differences.Add($"{item.Name}：{string.Join(" ", actual[i])}，Java {string.Join(" ", want.Files[i])}");
                }
            }
            compared += actual.Count;
        }
        Assert.Empty(differences);
        Assert.Equal(342, compared);
    }

    /// <summary>树表使用不分页的 list 接口，生成父节点和同级重名校验。前端与 SQL 逐个对照 Java 9be291b。</summary>
    [Fact]
    public void ExecuteTreeMatchesJava()
    {
        using var json = JsonDocument.Parse(System.IO.File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Codegen", "testdata", "tree.json")));
        var fixture = json.RootElement.GetProperty("fixture").Deserialize<FixtureCase>(Json)!;
        var expected = json.RootElement.GetProperty("files").Deserialize<List<string[]>>(Json)!;
        var files = CodegenEngine.Execute("MYSQL", fixture.Table, fixture.Columns);
        if (Environment.GetEnvironmentVariable("CODEGEN_DUMP") is { Length: > 0 } dump)
        {
            foreach (var file in files)
            {
                var target = Path.Combine(dump, "ctree", file.Path);
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                System.IO.File.WriteAllText(target, file.Code, new UTF8Encoding(false));
            }
        }
        Assert.Equal(expected, files.Skip(5).Select(file => new[] { file.Path, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(file.Code))) }).ToList());
        var controller = files.Single(file => file.Path.EndsWith("Controller.cs", StringComparison.Ordinal)).Code;
        Assert.Contains("[HttpGet(\"list\")]", controller, StringComparison.Ordinal);
        Assert.DoesNotContain("delete-list", controller, StringComparison.Ordinal);
        Assert.Contains("[HttpGet(\"export-excel\")]", controller, StringComparison.Ordinal);
        Assert.Contains("[PreAuthorize(\"infra:demo01-contact:export\")]", controller, StringComparison.Ordinal);
        Assert.Contains("ExportDemo01ContactExcelAsync([FromQueryObject] Demo01ContactListReqVO request)", controller, StringComparison.Ordinal);
        Assert.DoesNotContain("PageSize", controller, StringComparison.Ordinal);
        var service = files.Single(file => file.Path.EndsWith("Service.cs", StringComparison.Ordinal)).Code;
        Assert.Contains("it.ParentId == request.ParentId && it.Name == request.Name", service, StringComparison.Ordinal);
        Assert.Contains("if (request.ParentId is null || request.Name is null)\n        {\n            return;", service, StringComparison.Ordinal);
        Assert.Contains("same.SingleOrDefault() is { } existing && existing.Id != id", service, StringComparison.Ordinal);
        Assert.Contains("ParentIsChild", service, StringComparison.Ordinal);
        Assert.Contains("HasChildren", service, StringComparison.Ordinal);
        var errors = files.Single(file => file.Path.EndsWith("ErrorCodes.cs", StringComparison.Ordinal)).Code;
        Assert.Contains("ErrorCode ParentIsChild = new(", errors, StringComparison.Ordinal);
    }

    /// <summary>首版之外的前端类型与模板类型返回「功能未实现」。</summary>
    [Fact]
    public void UnsupportedTemplates()
    {
        var (fixtures, _) = Load();
        var base0 = fixtures[0];
        foreach (var (frontType, templateType) in new[] { (10, 1), (40, 1), (20, 99) })
        {
            var table = JsonSerializer.Deserialize<CodegenTableDO>(JsonSerializer.Serialize(base0.Table, Json), Json)!;
            table.FrontType = frontType;
            table.TemplateType = templateType;
            var e = Assert.Throws<ServiceException>(() => CodegenEngine.Execute("MYSQL", table, base0.Columns));
            Assert.Equal(GlobalErrorCodes.NotImplemented.Code, e.Code);
        }
    }

    [Fact]
    public void GobbleDirectiveLines()
    {
        const string Source = "a\n  <%if X%>\n  b\n<%end%>  \n  <%# 注释 %>\n <%Y%>\n<%v = 1%><%for z in Z%>\n";
        const string Want = "a\n<%if X%>  b\n<%end%><%# 注释 %> <%Y%>\n<%v = 1%><%for z in Z%>";
        Assert.Equal(Want, CodegenEngine.GobbleDirectiveLines(Source));
        Assert.Equal("{{\" \" -}}{%{b}%}", CodegenEngine.ToScriban("<%\" \" -%>\n  b"));
        Assert.Equal("{%{a}%}{{x}}{%{b}%}", CodegenEngine.ToScriban("a<%x%>b"));
        // 紧挨原样块边界的 - 与 ~ 是 Scriban 的空白控制符，改用字符串表达式
        Assert.Equal("{{\"--\"}}{%{ a}%}{{\"~\"}}{{x}}{{\"-~\"}}", CodegenEngine.ToScriban("-- a~<%x%>-~"));
    }

    [Fact]
    public void HutoolNaming()
    {
        (string Got, string Want)[] cases =
        [
            (CodegenNaming.ToSymbolCase("DictType", '_'), "dict_type"),
            (CodegenNaming.ToSymbolCase("Demo01Contact", '_'), "demo01_contact"),
            (CodegenNaming.ToSymbolCase("ABCDef", '_'), "ABC_def"),
            (CodegenNaming.ToSymbolCase("ABC", '_'), "ABC"),
            (CodegenNaming.ToSymbolCase("aBC", '-'), "a-BC"),
            (CodegenNaming.ToSymbolCase("Demo03Student", '-'), "demo03-student"),
            (CodegenNaming.ToSymbolCase("studentId", '-'), "student-id"),
            (CodegenNaming.ToCamelCase("dict_type"), "dictType"),
            (CodegenNaming.ToCamelCase("demo01_contact"), "demo01Contact"),
            (CodegenNaming.ToCamelCase("Abc"), "Abc"),
            (CodegenNaming.ToCamelCase("ab__CD_"), "abCd"),
            (CodegenNaming.SubBefore("system_dict_type", "_"), "system"),
            (CodegenNaming.SubBefore("dict", "_"), "dict"),
            (CodegenNaming.SubBefore("_dict", "_"), ""),
            (CodegenNaming.SubAfter("system_dict_type", "_"), "dict_type"),
            (CodegenNaming.SubAfter("dict", "_"), ""),
            (CodegenNaming.RemoveSuffixIgnoreCase("示例联系人表", "表"), "示例联系人"),
            (CodegenNaming.RemoveSuffixIgnoreCase("Users TABLE", "table"), "Users "),
            (CodegenNaming.RemovePrefix("SystemDept", "System"), "Dept"),
            (CodegenNaming.RemovePrefix("Dept", "system"), "Dept"),
            (CodegenNaming.SanitizeComment("a\"b'c"), "a“b‘c"),
            (CodegenNaming.RemoveLineContains("a\nxb\nc\n\n", "x"), "a\nc"),
            (CodegenNaming.RemoveLineContains("\nx\nb", "x"), "\nb"),
            (CodegenNaming.UnderlineToCamel("create_time"), "createTime"),
            (CodegenNaming.UnderlineToCamel("USER_ID"), "userId"),
            (CodegenNaming.UnderlineToCamel("userName"), "userName"),
            (CodegenNaming.UnderlineToCamel("Id"), "id"),
            (CodegenNaming.UnderlineToCamel("_a__b_"), "aB"),
            (CodegenNaming.UnderlineToCamel("c_int_unsigned"), "cIntUnsigned"),
            (CodegenNaming.UnderlineToCamel("Mixed_Case"), "mixedCase"),
        ];
        Assert.Empty(cases.Select((c, i) => (c, i)).Where(item => item.c.Got != item.c.Want)
            .Select(item => $"{item.i}：{item.c.Got}，期望 {item.c.Want}"));
    }

    [Fact]
    public void Types()
    {
        foreach (var (jdbc, length, scale, want) in new[]
                 {
                     ("DECIMAL", 10L, 2L, "BigDecimal"), ("DECIMAL", 10L, 0L, "Long"), ("DECIMAL", 5L, 0L, "Integer"),
                     ("DECIMAL", 4L, 0L, "Short"), ("DECIMAL", 19L, 0L, "BigDecimal"), ("BIT", 8L, 0L, "byte[]"), ("BIT", 1L, 0L, "Boolean"),
                     ("OTHER", 0L, 0L, "Object"), ("TIMESTAMP", 0L, 0L, "LocalDateTime"), ("LONGVARCHAR", 0L, 0L, "String"),
                     ("NUMERIC", 0L, 0L, "Short"), ("DISTINCT", 20L, 0L, "Object"),
                 })
        {
            Assert.Equal(want, CodegenMetaReader.JavaTypeOf(jdbc, length, scale));
        }
        // SQL Server 按类型名换算（Generator SqlServerTypeConvert），smallint、tinyint 都是 Integer，decimal 是 Double、不看精度
        foreach (var (typeName, jdbc, java) in new[]
                 {
                     ("bigint", "BIGINT", "Long"), ("int", "INTEGER", "Integer"), ("smallint", "SMALLINT", "Integer"), ("tinyint", "TINYINT", "Integer"),
                     ("bit", "BIT", "Boolean"), ("decimal", "DECIMAL", "Double"), ("numeric", "NUMERIC", "Double"), ("money", "DECIMAL", "BigDecimal"),
                     ("smallmoney", "DECIMAL", "BigDecimal"), ("float", "DOUBLE", "Float"), ("real", "REAL", "Float"), ("date", "DATE", "LocalDate"), ("time", "TIME", "LocalTime"),
                     ("datetime", "TIMESTAMP", "LocalDateTime"), ("datetime2", "TIMESTAMP", "LocalDateTime"), ("nvarchar", "NVARCHAR", "String"),
                     ("varchar", "VARCHAR", "String"), ("ntext", "LONGNVARCHAR", "String"), ("varbinary", "VARBINARY", "byte[]"),
                     ("timestamp", "BINARY", "LocalDateTime"), ("uniqueidentifier", "CHAR", "String"), ("sql_variant", "OTHER", "String"),
                 })
        {
            Assert.Equal((jdbc, java), (CodegenMetaReader.SqlServerJdbcType(typeName), CodegenMetaReader.SqlServerJavaType(typeName)));
        }
        Assert.Equal("BIT", CodegenMetaReader.MySqlJdbcType("tinyint", "tinyint(1)"));
        Assert.Equal("TINYINT", CodegenMetaReader.MySqlJdbcType("tinyint", "tinyint"));
        Assert.Equal("", CodegenMetaReader.FormatComment("  "));
        Assert.Equal("a\tb", CodegenMetaReader.FormatComment("a\r\nb"));
        Assert.Equal("", CodegenMetaReader.FormatComment("　"));
        Assert.Equal("", CodegenMetaReader.FormatComment(null));
    }

    [Fact]
    public void PostgresTypes()
    {
        foreach (var (typeName, typtype, category, want) in new[]
                 {
                     ("int8", "b", "N", "BIGINT"), ("oid", "b", "N", "BIGINT"), ("bool", "b", "B", "BIT"), ("text", "b", "S", "VARCHAR"),
                     ("timestamptz", "b", "D", "TIMESTAMP"), ("timetz", "b", "D", "TIME"), ("bytea", "b", "U", "BINARY"),
                     ("money", "b", "N", "DOUBLE"), ("xml", "b", "U", "SQLXML"), ("jsonb", "b", "U", "OTHER"), ("varbit", "b", "V", "OTHER"),
                     ("_int4", "b", "A", "ARRAY"), ("mood", "e", "E", "VARCHAR"), ("my_domain", "d", "S", "DISTINCT"),
                     ("my_row", "c", "C", "STRUCT"), ("char", "b", "Z", "CHAR"), ("refcursor", "b", "U", "OTHER"), ("point", "b", "G", "OTHER"),
                 })
        {
            Assert.Equal(want, CodegenMetaReader.PostgresJdbcType(typeName, typtype, category));
        }
        foreach (var (typeName, typmod, length, scale) in new[]
                 {
                     ("bool", -1L, 1L, 0L), ("bit", 8L, 8L, 0L), ("numeric", (10L << 16 | 2) + 4, 10L, 2L), ("numeric", -1L, 0L, 0L),
                     ("int4", -1L, 0L, 0L),
                 })
        {
            Assert.Equal((length, scale), CodegenMetaReader.PostgresLength(typeName, typmod));
        }
    }

    [Fact]
    public void DbTypeOfUrl()
    {
        var cases = new Dictionary<string, string>
        {
            ["jdbc:mysql://h/db"] = "MYSQL",
            ["JDBC:MYSQL://H/DB"] = "MYSQL",
            ["jdbc:mariadb://h"] = "MARIADB",
            ["jdbc:oracle:thin:@h"] = "ORACLE",
            ["jdbc:sqlserver2012://h"] = "OTHER",
            ["jdbc:sqlserver://h"] = "SQL_SERVER",
            ["jdbc:jtds:sqlserver://h"] = "SQL_SERVER2005",
            ["jdbc:postgresql://h/db"] = "POSTGRE_SQL",
            ["jdbc:dm8://h"] = "DM",
            ["jdbc:kingbase8://h"] = "KINGBASE_ES",
            ["jdbc:oscar://h"] = "OSCAR",
            ["jdbc:oceanbase://h"] = "OCEAN_BASE",
            ["jdbc:h2:mem:x"] = "H2",
            ["jdbc:highgo://h"] = "POSTGRE_SQL",
            ["jdbc:opengauss://h"] = "POSTGRE_SQL",
            ["jdbc:gaussdb://h"] = "POSTGRE_SQL",
            ["jdbc:greenplum://h"] = "OTHER",
        };
        foreach (var (url, want) in cases)
        {
            Assert.Equal(want, CodegenMetaReader.DbTypeOfUrl(url));
        }
    }

    /// <summary>导入的表名按逗号拆开，任一段匹配即选中；只有逗号时选中全部，系统表也在内。</summary>
    [Theory]
    [InlineData("a_user,b_user", "b_user", true)]
    [InlineData("a_user,b_user", "c_user", false)]
    [InlineData(",a_user,", "A_USER", true)]
    [InlineData("zzz,b_.*", "b_user", true)]
    [InlineData(",,", "ACT_x", true)]
    [InlineData("a_user, b_user", "b_user", false)]
    public void IncludeMatches(string name, string table, bool want) => Assert.Equal(want, CodegenMetaReader.IncludeMatches(name, table));

    [Fact]
    public void TableNameMatches()
    {
        var exclude = CodegenMetaReader.ExcludeTables;
        foreach (var (pattern, table, want) in new[]
                 {
                     (exclude[0], "act_x", true), (exclude[0], "QRTZ_X", true), (exclude[0], "act_", false), (exclude[1], "hs_x", true),
                     (exclude[2], "a$b", true), (exclude[2], "a$", true), (exclude[2], "$a", false), ("probe_types", "PROBE_TYPES", true),
                     ("probe.types", "probe_types", true), ("probe", "probe_types", false),
                 })
        {
            Assert.True(want == CodegenMetaReader.TableNameMatches(pattern, table), $"{pattern} / {table}");
        }
        // 先比较名字，不相等才当正则；不是合法正则时 Java 抛 PatternSyntaxException
        Assert.True(CodegenMetaReader.TableNameMatches("A[", "a["));
        Assert.ThrowsAny<ArgumentException>(() => CodegenMetaReader.TableNameMatches("[", "probe_types"));
    }

    [Fact]
    public void Builder()
    {
        var table = CodegenBuilder.BuildTable(new DbTableInfo("yudao_demo01_contact", "示例\"联系人\"表", true, []));
        Assert.Equal(("yudao", "demo01contact", "Demo01Contact", "示例“联系人“", "示例\"联系人\"表", CodegenBuilder.TemplateOne),
            (table.ModuleName, table.BusinessName, table.ClassName, table.ClassComment, table.TableComment, table.TemplateType));
        table = CodegenBuilder.BuildTable(new DbTableInfo("single", "", false, []));
        Assert.Equal(("single", "", ""), (table.ModuleName, table.BusinessName, table.ClassName));

        static DbField Field(string name, string property, string javaType, bool key) =>
            new(name, "VARCHAR", javaType, property, true, key, "说明\"引号'");
        var columns = CodegenBuilder.BuildColumns(7,
        [
            Field("id", "id", "Long", true), Field("user_name", "userName", "String", false), Field("status", "status", "Byte", false),
            Field("create_time", "createTime", "LocalDateTime", false), Field("updater", "updater", "String", false),
            Field("is_ok", "isOk", "Boolean", false), Field("avatar_url", "avatarUrl", "String", false),
            Field("birth_date", "birthDate", "LocalDate", false),
        ]);
        (bool, bool, bool, bool) Ops(int i) =>
            (columns[i].CreateOperation, columns[i].UpdateOperation, columns[i].ListOperation, columns[i].ListOperationResult);
        Assert.Equal(1, columns[0].OrdinalPosition);
        Assert.Equal((false, true, false, true), Ops(0));
        Assert.Equal("input", columns[0].HtmlType);
        var id = int.Parse(columns[0].Example!, System.Globalization.CultureInfo.InvariantCulture);
        Assert.InRange(id, 1, 32766);
        Assert.Equal((true, true, true, true), Ops(1));
        Assert.Equal("LIKE", columns[1].ListOperationCondition);
        Assert.Equal(("Integer", "radio"), (columns[2].JavaType, columns[2].HtmlType));
        Assert.Equal((false, false, true, true), Ops(3));
        Assert.Equal(("BETWEEN", "datetime"), (columns[3].ListOperationCondition, columns[3].HtmlType));
        Assert.Equal((false, false, false, false), Ops(4));
        Assert.Equal("radio", columns[5].HtmlType);
        Assert.Equal("https://www.iocoder.cn", columns[6].Example);
        Assert.Equal(("datetime", "BETWEEN", 8, "说明“引号‘", 7L),
            (columns[7].HtmlType, columns[7].ListOperationCondition, columns[7].OrdinalPosition, columns[7].ColumnComment, columns[7].TableId));
    }

    /// <summary>主子表命名检查：子表规范化类名重复（013）、MASTER_NORMAL 时子表属性名与主表字段重复（014），MASTER_ERP 不检查属性名。</summary>
    [Fact]
    public void MasterSymbols()
    {
        var master = new CodegenTableDO { Id = 1, ModuleName = "erp", ClassName = "ErpOrder", TemplateType = CodegenBuilder.TemplateMasterNormal };
        var columns = new List<CodegenColumnDO> { new() { JavaField = "item" } };
        CodegenTableDO Sub(long id, string className, bool many) =>
            new() { Id = id, ModuleName = "erp", ClassName = className, SubJoinMany = many, TemplateType = CodegenBuilder.TemplateSub };

        CodegenService.ValidateMasterSymbols(master, columns, [Sub(2, "ErpItems", false)]);
        var e = Assert.Throws<ServiceException>(() => CodegenService.ValidateMasterSymbols(master, columns, [Sub(2, "ErpOrder", false)]));
        Assert.Equal(ErrorCodeConstants.CodegenMasterTableNameDuplicate.Code, e.Code);
        Assert.Contains("Order", e.Message, StringComparison.Ordinal);
        e = Assert.Throws<ServiceException>(() => CodegenService.ValidateMasterSymbols(master, columns, [Sub(2, "ErpItem", false)]));
        Assert.Equal(ErrorCodeConstants.CodegenMasterTableFieldDuplicate.Code, e.Code);
        CodegenService.ValidateMasterSymbols(master, columns, [Sub(2, "ErpItem", true)]);
        master.TemplateType = CodegenBuilder.TemplateMasterErp;
        CodegenService.ValidateMasterSymbols(master, columns, [Sub(2, "ErpItem", false)]);
    }

    /// <summary>下载的 ZIP：按生成顺序的文件项（DEFLATE），没有目录项。</summary>
    [Fact]
    public void ZipEntries()
    {
        var bytes = CodegenService.Zip([new CodegenFile("a/b.cs", "类 A"), new CodegenFile("sql/sql.sql", "")], new DateTime(2026, 12, 8, 10, 0, 0));
        using var archive = new ZipArchive(new MemoryStream(bytes), ZipArchiveMode.Read);
        Assert.Equal(["a/b.cs", "sql/sql.sql"], archive.Entries.Select(entry => entry.FullName));
        using var reader = new StreamReader(archive.Entries[0].Open(), Encoding.UTF8);
        Assert.Equal("类 A", reader.ReadToEnd());
    }
}
