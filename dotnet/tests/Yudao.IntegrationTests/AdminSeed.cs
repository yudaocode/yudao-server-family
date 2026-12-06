using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// 管理端用例的现场造数：租户、部门、普通用户与只带指定权限的角色。所有行都带随机后缀，不改种子数据。
/// </summary>
internal static class AdminSeed
{
    public const string Password = "pass1234";

    public static string Tag() => Guid.NewGuid().ToString("N")[..8];

    /// <summary>执行一条 INSERT 并返回自增编号。</summary>
    public static Task<long> InsertAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetLongAsync(sql + "; SELECT LAST_INSERT_ID();", parameters);

    public static Task<int> ExecuteAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.ExecuteCommandAsync(sql, parameters);

    public static Task<long> ScalarAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetLongAsync(sql, parameters);

    public static Task<string> ScalarTextAsync(ServerFixture fixture, string sql, object? parameters = null) =>
        fixture.Db.Create().Ado.GetStringAsync(sql, parameters);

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
            new { username, password = BCrypt.Net.BCrypt.HashPassword(Password, 4), deptId, tenantId });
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
