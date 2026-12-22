using Xunit;
using Yudao.Framework.Db;

namespace Yudao.IntegrationTests;

/// <summary>
/// 管理端用例的现场造数：租户、部门、普通用户与只带指定权限的角色。所有行都带随机后缀，不改种子数据。
/// </summary>
internal static class AdminSeed
{
    public const string Password = "pass1234";

    public static string Tag() => Guid.NewGuid().ToString("N")[..8];

    /// <summary>
    /// 执行一条不带 id 列的 INSERT（按 MySQL 写）并返回生成的编号：MySQL 取自增，PostgreSQL 按 Java @KeySequence 取 <c>表_seq</c>
    /// （<see cref="TestSql"/> 补上 nextval）后 RETURNING，SQL Server 取 SCOPE_IDENTITY()。
    /// </summary>
    public static Task<long> InsertAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetLongAsync(fixture.Sql(sql) + fixture.Db.Dialect switch
        {
            DbDialect.PostgreSql => " RETURNING id",
            DbDialect.SqlServer => "; SELECT CAST(SCOPE_IDENTITY() AS bigint)",
            _ => "; SELECT LAST_INSERT_ID();",
        }, parameters);

    public static Task<int> ExecuteAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.ExecuteCommandAsync(fixture.Sql(sql), parameters);

    public static Task<long> ScalarAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetLongAsync(fixture.Sql(sql), parameters);

    public static Task<string> ScalarTextAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetStringAsync(fixture.Sql(sql), parameters);

    /// <summary>
    /// Java Long 的 JSON 输出（yudao NumberSerializer，固定 9be291b8 第 31 行）：严格落在 ±9007199254740991 之间输出数字，否则输出字符串。
    /// 编号由库生成时它的大小随方言与种子不同（如 MySQL 种子的 infra_file 自增从 2125185328793284743 起，PostgreSQL 的 infra_file_seq 从 1 起），
    /// 断言按实际值判定输出形式。
    /// </summary>
    public static long AssertJavaLong(System.Text.Json.JsonElement value)
    {
        const long MaxSafe = 9007199254740991L;
        if (value.ValueKind == System.Text.Json.JsonValueKind.String)
        {
            var parsed = long.Parse(value.GetString()!, System.Globalization.CultureInfo.InvariantCulture);
            Assert.False(parsed is > -MaxSafe and < MaxSafe, $"安全范围内的 Long 应输出数字：{parsed}");
            return parsed;
        }
        Assert.Equal(System.Text.Json.JsonValueKind.Number, value.ValueKind);
        var number = value.GetInt64();
        Assert.True(number is > -MaxSafe and < MaxSafe, $"超出安全范围的 Long 应输出字符串：{number}");
        return number;
    }

    /// <summary>PostgreSQL 上表的主键序列（Java @KeySequence 的 <c>表_seq</c>）当前的 last_value。</summary>
    public static Task<long> SequenceLastValueAsync(ServerFixture fixture, string table) =>
        ScalarAsync(fixture, $"SELECT last_value FROM {table}_seq");

    /// <summary>SQL Server 上给 dbo 下的表与列写注释（MS_Description 扩展属性，同 sql/sqlserver 脚本）的语句。</summary>
    public static string SqlServerComments(string table, string tableComment, params (string Column, string Comment)[] columns)
    {
        var prefix = $"EXEC sp_addextendedproperty 'MS_Description', N'{{0}}', 'SCHEMA', N'dbo', 'TABLE', N'{table}'";
        string Property(string comment) => prefix.Replace("{0}", comment, StringComparison.Ordinal);
        return string.Join("; ", columns.Select(item => $"{Property(item.Comment)}, 'COLUMN', N'{item.Column}'").Prepend(Property(tableComment)));
    }

    /// <summary>
    /// 把实际取到的值记到本轮运行目录的 evidence.log，供汇报引用。目录取 YUDAO_IT_RUN_DIR（scripts/integration-test.sh 以绝对路径传入；直接运行
    /// dotnet test 时未设置则不记，相对路径会按测试运行器切换后的工作目录解析）。
    /// </summary>
    public static void Evidence(string line)
    {
        var dir = Environment.GetEnvironmentVariable("YUDAO_IT_RUN_DIR");
        if (!string.IsNullOrEmpty(dir))
        {
            File.AppendAllText(Path.Combine(dir, "evidence.log"), "[evidence] " + line + Environment.NewLine);
        }
    }

    /// <summary>系统租户（套餐 0），开启且不过期。</summary>
    public static Task<long> CreateTenantAsync(ServerFixture fixture) =>
        InsertAsync(fixture, "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) " +
            "VALUES (@name, 'it', 0, '', 0, '2099-01-01 00:00:00', 100)", new { name = "it-tenant-" + Tag() });

    public static Task<long> CreateDeptAsync(ServerFixture fixture, long tenantId, string name, long parentId = 0) =>
        InsertAsync(fixture, "INSERT INTO system_dept (name, parent_id, sort, status, tenant_id) VALUES (@name, @parentId, 0, 0, @tenantId)",
            new { name, parentId, tenantId });

    /// <summary>
    /// 在租户下建一个普通用户和一个只拥有指定权限的普通角色（权限用新建的按钮菜单承载），返回 (用户编号, 角色编号, 访问令牌)。
    /// </summary>
    public static async Task<(long UserId, long RoleId, string Token)> GrantedUserAsync(ServerFixture fixture, long tenantId,
        string[] permissions, int dataScope = 1, long? deptId = null)
    {
        var suffix = Tag();
        var username = "it" + suffix;
        var userId = await InsertAsync(fixture,
            "INSERT INTO system_users (username, password, nickname, dept_id, status, tenant_id) VALUES (@username, @password, @username, @deptId, 0, @tenantId)",
            // deptId 为 null 时按 bigint 传参：PostgreSQL 不把无类型的 text 参数写进 bigint 列
            new SqlSugar.SugarParameter[]
            {
                new("@username", username), new("@password", BCrypt.Net.BCrypt.HashPassword(Password, 4)),
                new("@deptId", deptId, System.Data.DbType.Int64), new("@tenantId", tenantId),
            });
        var roleId = await InsertAsync(fixture,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) " +
            "VALUES ('it 角色', @code, 0, @dataScope, '', 0, 2, @tenantId)", new { code = "it_" + suffix, dataScope, tenantId });
        await ExecuteAsync(fixture, "INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (@userId, @roleId, @tenantId)",
            new { userId, roleId, tenantId });
        foreach (var permission in permissions)
        {
            var menuId = await InsertAsync(fixture,
                "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status) VALUES (@name, @permission, 3, 0, 0, '', '#', 0)",
                new { name = "it " + permission + " " + suffix, permission });
            await ExecuteAsync(fixture, "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (@roleId, @menuId, @tenantId)",
                new { roleId, menuId, tenantId });
        }
        var (_, token, _, _) = await Http.LoginAsync(fixture.Client, username, Password, tenantId);
        return (userId, roleId, token);
    }

    /// <summary>以根租户 admin（超级管理员）调用。</summary>
    public static async Task<string> AdminTokenAsync(ServerFixture fixture) => (await Http.LoginAsync(fixture.Client)).AccessToken;

    public static Task<System.Text.Json.JsonElement> CallAsync(ServerFixture fixture, HttpMethod method, string url, string token,
        object? json = null, long tenantId = 1) =>
        Http.SendAsync(fixture.Client, method, "/admin-api" + url, json, tenantId, token);

    public static void AssertInvalid(System.Text.Json.JsonElement result, string message) =>
        Http.AssertError(result, 400, "请求参数不正确:" + message);

    public static void AssertSystemError(System.Text.Json.JsonElement result) => Http.AssertError(result, 500, "系统异常");

    public static CancellationToken Ct => TestContext.Current.CancellationToken;
}
