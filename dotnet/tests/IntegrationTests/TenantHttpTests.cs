using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// System 租户与租户套餐管理的 HTTP 契约：创建租户（新租户里的租户管理员角色、账号、联系人回写、操作日志，失败整体回滚）、
/// 套餐改菜单与租户换套餐时的角色菜单传播、系统租户与在用套餐的保护、参数校验先于权限、null 成员与空集合。
/// 断言来源（Java 9be291b8）：TenantServiceImpl、TenantPackageServiceImpl、TenantController、TenantPackageController、ErrorCodeConstants。
/// </summary>
public sealed class TenantHttpTests(ServerFixture fixture)
{
    private const long ExpireMillis = 4_070_908_800_000;

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, json, tenantId);

    private Task<long> CreateMenuAsync(string permission) =>
        AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status) VALUES (@name, @permission, 3, 0, 0, '', '#', 0)",
            new { name = "it " + permission, permission });

    private async Task<long[]> RoleMenusAsync(long roleId) =>
        [.. (await fixture.Db.Create().Ado.SqlQueryAsync<long>(
            fixture.Sql("SELECT menu_id FROM system_role_menu WHERE role_id = @roleId AND deleted = b'0' ORDER BY menu_id"), new { roleId },
            AdminSeed.Ct))];

    private async Task<List<string>> OperateLogsAsync(long tenantId, string type, long bizId) =>
        await fixture.Db.Create().Ado.SqlQueryAsync<string>(
            "SELECT CONCAT(sub_type, '|', action) FROM system_operate_log WHERE tenant_id = @tenantId AND type = @type AND biz_id = @bizId ORDER BY id",
            new { tenantId, type, bizId }, AdminSeed.Ct);

    private static object Tenant(string name, long packageId, int accountCount, string? username, string? password, string[]? websites = null,
        long? id = null) => new
        {
            id,
            name,
            contactName = "联系人" + name,
            contactMobile = "15601691300",
            status = 0,
            websites = websites ?? [],
            packageId,
            expireTime = ExpireMillis,
            accountCount,
            username,
            password,
        };

    [Fact]
    public async Task CreateRollbackAndPackagePropagation()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var menu1 = await CreateMenuAsync($"it:{suffix}:one");
        var menu2 = await CreateMenuAsync($"it:{suffix}:two");
        var menu3 = await CreateMenuAsync($"it:{suffix}:three");
        var packageName = "it 套餐 " + suffix;
        var packageId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = packageName, status = 0, menuIds = new[] { menu2, menu1, menu2 } })).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = packageName, status = 0, menuIds = Array.Empty<long>() }), 1_002_016_003, "已经存在该名字的租户套餐");
        var package = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/tenant-package/get?id={packageId}", token));
        Assert.Equal((packageName, 0, ""), (package.GetProperty("name").GetString(), package.GetProperty("status").GetInt32(),
            package.GetProperty("remark").GetString()));
        Assert.Equal(new[] { menu1, menu2 }, package.GetProperty("menuIds").EnumerateArray().Select(item => item.GetInt64()).Order());

        // 配额为 0：创建管理员失败，租户、角色、用户整体回滚，也不写操作日志
        var name = "it-tenant-" + suffix;
        var username = "itadm" + suffix;
        var lastRole = await AdminSeed.ScalarAsync(fixture, "SELECT COALESCE(MAX(id), 0) FROM system_role");
        var lastLog = await AdminSeed.ScalarAsync(fixture, "SELECT COALESCE(MAX(id), 0) FROM system_operate_log");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", token, Tenant(name, packageId, 0, username, "pass1234")),
            1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(0)！");
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_tenant WHERE name = @name", new { name }));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE username = @username", new { username }));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_role WHERE id > @lastRole", new { lastRole }));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_operate_log WHERE id > @lastLog AND type IN ('SYSTEM 角色', 'SYSTEM 用户')",
            new { lastLog }));

        string[] websites = [$"a{suffix}.it", $"b{suffix}.it"];
        var tenantId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant/create", token,
            Tenant(name, packageId, 5, username, "pass1234", websites))).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", token, Tenant(name, packageId, 5, username, "pass1234")),
            1_002_015_004, $"名字为【{name}】的租户已存在");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", token,
            Tenant(name + "x", packageId, 5, username, "pass1234", [$"c{suffix}.it", websites[1]])), 1_002_015_005, $"域名为【{websites[1]}】的租户已存在");

        // 新租户里：租户管理员角色（系统内置、套餐菜单）、管理员账号（昵称取联系人）、联系人回写；操作日志记在新租户下
        var adminId = await AdminSeed.ScalarAsync(fixture,
            "SELECT u.id FROM system_users u JOIN system_tenant t ON t.contact_user_id = u.id WHERE t.id = @tenantId AND u.tenant_id = @tenantId " +
            "AND u.username = @username AND u.nickname = @nickname AND u.mobile = '15601691300' AND t.websites = @text AND t.updater = '1'",
            new { tenantId, username, nickname = "联系人" + name, text = string.Join(',', websites) });
        var adminRole = await AdminSeed.ScalarAsync(fixture,
            "SELECT id FROM system_role WHERE tenant_id = @tenantId AND code = 'tenant_admin' AND name = '租户管理员' AND type = 1 AND sort = 0 " +
            "AND status = 0 AND data_scope = 1 AND remark = '系统自动生成' AND creator = '1'", new { tenantId });
        Assert.Equal(new[] { menu1, menu2 }, await RoleMenusAsync(adminRole));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_user_role WHERE user_id = @adminId AND role_id = @adminRole AND tenant_id = @tenantId AND deleted = b'0'",
            new { adminId, adminRole, tenantId }));
        Assert.Equal(["创建角色|创建了角色【租户管理员】"], await OperateLogsAsync(tenantId, "SYSTEM 角色", adminRole));
        Assert.Equal([$"创建用户|创建了用户【联系人{name}】"], await OperateLogsAsync(tenantId, "SYSTEM 用户", adminId));
        var (_, adminToken, _, _) = await Http.LoginAsync(fixture.Client, username, "pass1234", tenantId);
        var info = Http.AssertSuccess(await Http.SendAsync(fixture.Client, HttpMethod.Get, "/admin-api/system/auth/get-permission-info", null, tenantId,
            adminToken));
        Assert.Equal(new[] { $"it:{suffix}:one", $"it:{suffix}:two" }, info.GetProperty("permissions").EnumerateArray().Select(item => item.GetString()).Order());

        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/tenant/get?id={tenantId}", token));
        Assert.Equal((name, packageId, 5, ExpireMillis), (got.GetProperty("name").GetString(), got.GetProperty("packageId").GetInt64(),
            got.GetProperty("accountCount").GetInt32(), got.GetProperty("expireTime").GetInt64()));
        Assert.Equal(websites, got.GetProperty("websites").EnumerateArray().Select(item => item.GetString()!).ToArray());
        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/tenant/page?pageNo=1&pageSize=10&name={Uri.EscapeDataString(name)}", token));
        Assert.Equal(1, page.GetProperty("total").GetInt64());

        // 套餐改菜单：租户管理员换成套餐菜单，其它角色只保留与套餐的交集
        var ordinary = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES ('it 普通', @code, 0, 1, '', 0, 2, @tenantId)",
            new { code = "it_ord_" + suffix, tenantId });
        foreach (var menu in new[] { menu1, menu2 })
        {
            await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (@ordinary, @menu, @tenantId)",
                new { ordinary, menu, tenantId });
        }
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/tenant-package/update", token,
            new { id = packageId, name = packageName, status = 0, menuIds = new[] { menu1, menu3 } })).GetBoolean());
        Assert.Equal(new[] { menu1, menu3 }, await RoleMenusAsync(adminRole));
        Assert.Equal(new[] { menu1 }, await RoleMenusAsync(ordinary));
        // 菜单不变（顺序不同）时不传播：套餐外的授权留着
        await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (@ordinary, @menu2, @tenantId)",
            new { ordinary, menu2, tenantId });
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/tenant-package/update", token,
            new { id = packageId, name = packageName, status = 0, menuIds = new[] { menu3, menu1 }, remark = "改" })).GetBoolean());
        Assert.Equal(new[] { menu1, menu2 }, await RoleMenusAsync(ordinary));
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete?id={packageId}", token), 1_002_016_001,
            "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete-list?ids={packageId}", token), 1_002_016_001,
            "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");

        // 租户换套餐：同一事务里按新套餐调整角色菜单
        var package2 = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = packageName + "2", status = 0, menuIds = new[] { menu2 } })).GetInt64();
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/tenant/update", token,
            Tenant(name, package2, 5, null, null, id: tenantId))).GetBoolean());
        Assert.Equal(new[] { menu2 }, await RoleMenusAsync(adminRole));
        Assert.Equal(new[] { menu2 }, await RoleMenusAsync(ordinary));
        Assert.Equal(package2, await AdminSeed.ScalarAsync(fixture, "SELECT package_id FROM system_tenant WHERE id = @tenantId", new { tenantId }));

        // 系统租户（套餐 0）不能修改、删除；删除租户后套餐不再在用
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/tenant/update", token, Tenant("x" + suffix, package2, 5, null, null, id: 1)),
            1_002_015_003, "系统租户不能进行修改、删除等操作！");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/tenant/delete?id=1", token), 1_002_015_003, "系统租户不能进行修改、删除等操作！");
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/tenant/delete?id={tenantId}", token)).GetBoolean());
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/tenant/get?id={tenantId}", token)).ValueKind);
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/tenant/delete?id={tenantId}", token), 1_002_015_000, "租户不存在");
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete-list?ids={packageId},{package2}", token))
            .GetBoolean());
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_tenant_package WHERE id IN (@packageId, @package2) AND deleted = b'0'", new { packageId, package2 }));
    }

    [Fact]
    public async Task ValidationPermissionsAndWire()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var disabled = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES (@name, 1, '', '[]')", new { name = "it 停用 " + suffix });
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", token, Tenant("it-d-" + suffix, disabled, 5, "itd" + suffix, "pass1234")),
            1_002_016_002, $"名字为【it 停用 {suffix}】的租户套餐已被禁用");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", token, Tenant("it-n-" + suffix, 0, 5, "itn" + suffix, "pass1234")),
            1_002_016_000, "租户套餐不存在");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/tenant/create", token, Tenant("it-u-" + suffix, disabled, 5, null, null)),
            "用户账号、密码不能为空");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token, new { name = "x" + suffix, status = 0 }),
            "关联的菜单编号不能为空");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "x" + suffix, status = 3, menuIds = Array.Empty<long>() }), "状态必须是 [0, 1]");
        // 套餐 menuIds 的 null 成员照 Java 存进 JSON 列（TenantPackageDO 的 Set<Long> 由 JacksonTypeHandler 写出）
        var nullMenuPackage = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "x" + suffix, status = 0, menuIds = new long?[] { null } })).GetInt64();
        Assert.Equal("[null]", await AdminSeed.ScalarTextAsync(fixture,
            "SELECT menu_ids FROM system_tenant_package WHERE id = @id", new { id = nullMenuPackage }));
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/tenant-package/update", token,
            new { name = "x" + suffix, status = 0, menuIds = Array.Empty<long>() }), 1_002_016_000, "租户套餐不存在");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/tenant-package/delete?id=999999999", token), 1_002_016_000, "租户套餐不存在");

        // 批删：租户 null 成员报不存在、空集合成功；套餐 null 成员计数为 0
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/tenant/delete-list?ids=,", token), 1_002_015_000, "租户不存在");
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/tenant/delete-list?ids=", token)).GetBoolean());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete-list?ids={disabled},", token)).GetBoolean());
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/tenant/page?pageNo=0&pageSize=10", token), "页码最小值为 1");

        // 没有权限码：参数校验先于 403；套餐精简列表只要求登录（只含开启的套餐）
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, userToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, []);
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/tenant/create", userToken, new
        {
            name = "x",
            status = 0,
            packageId = disabled,
            expireTime = ExpireMillis,
            accountCount = 5,
            username = "itx" + suffix,
            password = "pass1234",
        }, tenantId), "联系人不能为空");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", userToken,
            Tenant("it-f-" + suffix, disabled, 5, "itf" + suffix, "pass1234"), tenantId), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/tenant/page?pageNo=1&pageSize=10", userToken, tenantId: tenantId), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/tenant-package/page?pageNo=1&pageSize=10", userToken, tenantId: tenantId), 403,
            "没有该操作权限");
        var simple = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/tenant-package/get-simple-list", userToken, tenantId: tenantId));
        Assert.DoesNotContain(disabled, simple.EnumerateArray().Select(item => item.GetProperty("id").GetInt64()));
    }
}
