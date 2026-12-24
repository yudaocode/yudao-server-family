using System.Net.Http.Json;
using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// System 角色、授权与操作日志的 HTTP 契约：角色增删改查与操作日志（提交后写、差异文案）、内置角色保护、角色菜单按租户套餐过滤、
/// 用户角色与数据范围的分配（null 成员、显式 null）、两租户隔离、权限码、不校验的角色分页。
/// 断言来源（Java 9be291b8）：RoleServiceImpl、PermissionServiceImpl、PermissionController、OperateLogServiceImpl、
/// LogRecordConstants 与 mzt-biz-log 默认差异模板。
/// </summary>
public sealed class RolePermissionHttpTests(ServerFixture fixture)
{
    private static readonly long[] SuperAdminRole = [1];

    private static readonly long[] DeptIds = [17, 2, 1, 17];

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, json, tenantId);

    private static long[] Longs(JsonElement array) => [.. array.EnumerateArray().Select(item => item.GetInt64())];

    private async Task<List<string[]>> OperateLogsAsync(long tenantId, long bizId)
    {
        var rows = await fixture.Db.Create().Ado.SqlQueryAsync<OperateLogRow>(
            fixture.Sql("SELECT sub_type AS SubType, action AS Action, user_id AS UserId, request_method AS Method, request_url AS Url, " +
            "CONCAT(creator, '|', updater) AS Audit FROM system_operate_log WHERE tenant_id = @tenantId AND type = 'SYSTEM 角色' AND biz_id = @bizId ORDER BY id"),
            new { tenantId, bizId });
        return [.. rows.Select(row => new[] { row.SubType, row.Action, row.UserId.ToString(System.Globalization.CultureInfo.InvariantCulture),
            row.Method ?? "", row.Url ?? "", row.Audit ?? "" })];
    }

    private sealed class OperateLogRow
    {
        public string SubType { get; set; } = "";

        public string Action { get; set; } = "";

        public long UserId { get; set; }

        public string? Method { get; set; }

        public string? Url { get; set; }

        public string? Audit { get; set; }
    }

    private Task<long> CreateMenuAsync(string permission) =>
        AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status) VALUES (@name, @permission, 3, 0, 0, '', '#', 0)",
            new { name = "it " + permission, permission });

    [Fact]
    public async Task RoleCrudWritesOperateLogsAfterCommit()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var name = "it 角色 " + suffix;
        var code = "it_log_" + suffix;
        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name, code, sort = 1, status = 0, remark = "备注" })).GetInt64();

        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/role/create", token, new { name, code = "x" + code, sort = 1, status = 0 }),
            1_002_002_001, $"已经存在名为【{name}】的角色");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/role/create", token, new { name = "x" + name, code, sort = 1, status = 0 }),
            1_002_002_002, $"已经存在标识为【{code}】的角色");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "x" + name, code = "super_admin", sort = 1, status = 0 }), 1_002_002_005, "标识【super_admin】不能使用");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "x" + name, code = "y" + code, sort = 1, status = 5 }), "状态必须是 [0, 1]");

        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/role/get?id={roleId}", token));
        Assert.Equal((2, 1, 0), (got.GetProperty("type").GetInt32(), got.GetProperty("dataScope").GetInt32(), got.GetProperty("status").GetInt32()));
        Assert.Equal(JsonValueKind.Null, got.GetProperty("dataScopeDeptIds").ValueKind);

        // 更新：不传 remark 时不改该列，差异里按「删除了」记录（与 Java 比较修改前的角色与请求一致）
        var renamed = name + "改";
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/role/update", token,
            new { id = roleId, name = renamed, code, sort = 2, status = 0 })).GetBoolean());
        got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/role/get?id={roleId}", token));
        Assert.Equal((renamed, 2, "备注"), (got.GetProperty("name").GetString(), got.GetProperty("sort").GetInt32(), got.GetProperty("remark").GetString()));
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/role/delete?id={roleId}", token)).GetBoolean());
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/role/delete?id={roleId}", token), 1_002_002_000, "角色不存在");

        const string Url = "/admin-api/system/role/";
        Assert.Equal(
            [
                ["创建角色", $"创建了角色【{name}】", "1", "POST", Url + "create", "1|1"],
                ["更新角色", $"更新了角色【{name}】: 【角色名称】从【{name}】修改为【{renamed}】；删除了【备注】：【备注】；【显示顺序】从【1】修改为【2】",
                    "1", "PUT", Url + "update", "1|1"],
                ["删除角色", $"删除了角色【{renamed}】", "1", "DELETE", Url + "delete", "1|1"],
            ],
            await OperateLogsAsync(1, roleId));

        // 失败的操作不写日志；分页按编号倒序并填用户昵称，详情不填
        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/operate-log/page?pageNo=1&pageSize=10&bizId={roleId}&type=角色", token));
        Assert.Equal(3L, page.GetProperty("total").GetInt64());
        var list = page.GetProperty("list").EnumerateArray().ToList();
        Assert.Equal(["删除角色", "更新角色", "创建角色"], list.Select(item => item.GetProperty("subType").GetString()));
        Assert.Equal("芋道源码", list[0].GetProperty("userName").GetString());
        var detail = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/operate-log/get?id={list[0].GetProperty("id").GetInt64()}", token));
        Assert.Equal(JsonValueKind.Null, detail.GetProperty("userName").ValueKind);
        Assert.Equal(roleId, detail.GetProperty("bizId").GetInt64());
    }

    /// <summary>
    /// 操作日志不截断（Java 9be291b8 实跑）：User-Agent 正好等于列宽时原样写入；多一个字符时写库失败，只丢操作日志，角色照常创建。
    /// user_agent 列宽 512，SQL Server 是 1024。
    /// </summary>
    [Theory]
    [InlineData(0, 1)]
    [InlineData(1, 0)]
    public async Task OversizedUserAgentLosesOnlyTheOperateLog(int excess, long logs)
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var agent = suffix + new string('a', (fixture.IsSqlServer ? 1024 : 512) + excess - suffix.Length);
        using var request = new HttpRequestMessage(HttpMethod.Post, "/admin-api/system/role/create")
        {
            Content = JsonContent.Create(new { name = "it 角色 " + suffix, code = "it_ua_" + suffix, sort = 1, status = 0 }),
        };
        request.Headers.Add("tenant-id", "1");
        request.Headers.Add("Authorization", "Bearer " + token);
        Assert.True(request.Headers.TryAddWithoutValidation("User-Agent", agent));
        using var response = await fixture.Client.SendAsync(request, Http.Ct);
        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync(Http.Ct));
        var roleId = Http.AssertSuccess(document.RootElement).GetInt64();

        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_role WHERE id = @roleId", new { roleId }));
        Assert.Equal(logs, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_operate_log WHERE type = 'SYSTEM 角色' AND biz_id = @roleId", new { roleId }));
        Assert.Equal(logs, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_operate_log WHERE biz_id = @roleId AND user_agent = @agent", new { roleId, agent }));
    }

    [Fact]
    public async Task SystemRolesAndNullMembersInDeleteList()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var systemRole = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES (@name, @code, 0, 1, '', 0, 1, 1)",
            new { name = "内置" + suffix, code = "sys_" + suffix });
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/role/update", token,
            new { id = systemRole, name = "内置" + suffix, code = "sys_" + suffix, sort = 0, status = 0 }), 1_002_002_003, "不能操作类型为系统内置的角色");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/role/delete?id={systemRole}", token), 1_002_002_003, "不能操作类型为系统内置的角色");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId = systemRole, dataScope = 1 }), 1_002_002_003, "不能操作类型为系统内置的角色");
        // id 为 null 的更新：selectById(null) 查不到
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/role/update", token,
            new { name = "x" + suffix, code = "x_" + suffix, sort = 0, status = 0 }), 1_002_002_000, "角色不存在");

        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "批删" + suffix, code = "nd_" + suffix, sort = 1, status = 0 })).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/role/delete-list?ids={roleId},,", token), 1_002_002_000, "角色不存在");
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_role WHERE id = @roleId AND deleted = b'0'", new { roleId }));
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/role/delete-list?ids=", token)).GetBoolean());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/role/delete-list?ids={roleId}", token)).GetBoolean());
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_role WHERE id = @roleId AND deleted = b'1' AND updater = '1'", new { roleId }));
        // 批量删除没有操作日志
        Assert.Equal(["创建角色"], (await OperateLogsAsync(1, roleId)).Select(row => row[0]));
    }

    [Fact]
    public async Task AssignRoleMenuUserRoleAndCleanupOnDelete()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var menuA = await CreateMenuAsync($"it:{suffix}:a");
        var menuB = await CreateMenuAsync($"it:{suffix}:b");
        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "授权" + suffix, code = "grant_" + suffix, sort = 1, status = 0 })).GetInt64();

        // null 成员与不存在的菜单在按租户菜单过滤时去掉（系统租户为全部菜单）
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", token,
            new { roleId, menuIds = new object?[] { null, menuA, menuB, 999_999_999_999L } })).GetBoolean());
        Assert.Equal([menuA, menuB], Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/permission/list-role-menus?roleId={roleId}", token))).Order());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", token,
            new { roleId, menuIds = new[] { menuB } })).GetBoolean());
        Assert.Equal([menuB], Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/permission/list-role-menus?roleId={roleId}", token))));
        // 新增授权补审计字段（insertBatch），收回授权只标记删除
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_role_menu WHERE role_id = @roleId AND menu_id = @menuA AND deleted = b'1' AND creator = '1' AND tenant_id = 1",
            new { roleId, menuA }));
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", token,
            new { roleId, menuIds = (long[]?)null }));
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", token, new { menuIds = new[] { menuA } }),
            "角色编号不能为空");

        // 超级管理员角色：list-role-menus 返回全部菜单
        var all = Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/permission/list-role-menus?roleId=1", token)));
        Assert.Contains(menuA, all);

        var userId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES (@username, '', 'n', 0, 1)",
            new { username = "itgrant" + suffix });
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-user-role", token,
            new { userId, roleIds = new[] { roleId } })).GetBoolean());
        // roleIds 含 null（或空串）：Java 插入 role_id 为 NULL 失败、整体回滚，原有角色不变
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/system/permission/assign-user-role", token,
            new { userId, roleIds = new object?[] { null, "" } }));
        Assert.Equal([roleId], Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/permission/list-user-roles?userId={userId}", token))));

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/role/delete?id={roleId}", token)).GetBoolean());
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_role_menu WHERE role_id = @roleId AND deleted = b'0'", new { roleId }));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_user_role WHERE role_id = @roleId AND deleted = b'0'", new { roleId }));

        // roleIds 显式 null 按空集合：删除全部角色
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-user-role", token,
            new { userId, roleIds = SuperAdminRole })).GetBoolean());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-user-role", token,
            new { userId, roleIds = (long[]?)null })).GetBoolean());
        Assert.Empty(Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/permission/list-user-roles?userId={userId}", token))));
    }

    [Fact]
    public async Task AssignRoleDataScope()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "范围" + suffix, code = "scope_" + suffix, sort = 1, status = 0 })).GetInt64();
        Task<string> ColumnAsync() => fixture.Db.Create().Ado.GetStringAsync(
            "SELECT CONCAT(data_scope, '|', data_scope_dept_ids) FROM system_role WHERE id = @roleId", new { roleId });

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId, dataScope = 2, dataScopeDeptIds = DeptIds })).GetBoolean());
        // Java HashSet 的遍历顺序：17 与 1 同在 1 号桶（按插入顺序），2 在 2 号桶
        Assert.Equal("2|[17,1,2]", await ColumnAsync());
        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/role/get?id={roleId}", token));
        Assert.Equal([17L, 1L, 2L], Longs(got.GetProperty("dataScopeDeptIds")));

        // 显式 null 不改该列；缺省为空集合
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId, dataScope = 3, dataScopeDeptIds = (long[]?)null })).GetBoolean());
        Assert.Equal("3|[17,1,2]", await ColumnAsync());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId, dataScope = 4 })).GetBoolean());
        Assert.Equal("4|[]", await ColumnAsync());

        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId, dataScope = 9 }), "数据范围必须是 [1, 2, 3, 4, 5]");
        // null 成员照 Java（Jackson 照收进 HashSet、JacksonTypeHandler 写出 null）存成 [null]，同 e2e test_system_binding 的 test_null_members
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId, dataScope = 2, dataScopeDeptIds = new long?[] { null } })).GetBoolean());
        Assert.Equal("2|[null]", await ColumnAsync());
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token,
            new { roleId = 999_999_999_999L, dataScope = 1 }), 1_002_002_000, "角色不存在");
    }

    [Fact]
    public async Task TenantPackageLimitsRoleMenusAndTenantsAreIsolated()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var menuA = await CreateMenuAsync($"it:{suffix}:pa");
        var menuB = await CreateMenuAsync($"it:{suffix}:pb");
        var packageId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES (@name, 0, '', @menuIds)",
            new { name = "it 套餐 " + suffix, menuIds = $"[{menuA}]" });
        var tenantId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) " +
            "VALUES (@name, 'it', 0, '', @packageId, '2099-01-01 00:00:00', 100)", new { name = "it-pkg-" + suffix, packageId });
        var (_, _, tenantToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId,
            ["system:permission:assign-role-menu", "system:role:query", "system:operate-log:query"]);
        // 授权的目标角色与调用者自己的角色分开，避免收回调用者的权限
        var roleId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) " +
            "VALUES (@name, @code, 0, 1, '', 0, 2, @tenantId)", new { name = "it 目标 " + suffix, code = "target_" + suffix, tenantId });

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", tenantToken,
            new { roleId, menuIds = new[] { menuA, menuB } }, tenantId)).GetBoolean());
        Assert.Equal([menuA], Longs(Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/permission/list-role-menus?roleId={roleId}", tenantToken, tenantId: tenantId))));

        // 另一个租户的角色、操作日志在当前租户读不到、改不到
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/role/get?id={roleId}", token)).ValueKind);
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/role/delete?id={roleId}", token), 1_002_002_000, "角色不存在");
        var logId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_operate_log (user_id, type, sub_type, biz_id, action, tenant_id) VALUES (1, 'it 跨租户', '查询', @roleId, 'it', @tenantId)",
            new { roleId, tenantId });
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/operate-log/get?id={logId}", token)).ValueKind);
        Assert.Equal(0L, Http.AssertSuccess(await CallAsync(HttpMethod.Get,
            $"/system/operate-log/page?pageNo=1&pageSize=10&bizId={roleId}&type=it 跨租户", token)).GetProperty("total").GetInt64());
        var own = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/operate-log/page?pageNo=1&pageSize=10&bizId={roleId}",
            tenantToken, tenantId: tenantId));
        Assert.Equal(logId, own.GetProperty("list")[0].GetProperty("id").GetInt64());
        // 同名、同标识的角色只在本租户内判重
        var foreignName = "跨租户角色" + suffix;
        var foreignCode = "foreign_" + suffix;
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET name = @foreignName, code = @foreignCode WHERE id = @roleId",
            new { foreignName, foreignCode, roleId });
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = foreignName, code = foreignCode, sort = 0, status = 0 }));
    }

    [Fact]
    public async Task PermissionCodesComeAfterValidationAndRolePageIsNotValidated()
    {
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, token) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["system:post:query"]);
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "x", code = "y", sort = 1, status = 5 }, tenantId), "状态必须是 [0, 1]");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "x", code = "y", sort = 1, status = 0 }, tenantId), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/permission/list-user-roles?userId=1", token, tenantId: tenantId),
            403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/operate-log/page?pageNo=1&pageSize=10", token, tenantId: tenantId),
            403, "没有该操作权限");
        // 只要求登录
        Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/role/simple-list", token, tenantId: tenantId));

        var adminToken = await AdminSeed.AdminTokenAsync(fixture);
        var roles = await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_role WHERE tenant_id = 1 AND deleted = b'0'");
        // 负的 pageSize（不是 -1）：分页插件不统计、不加 LIMIT
        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/role/page?pageSize=-5", adminToken));
        Assert.Equal((0L, (int)roles), (page.GetProperty("total").GetInt64(), page.GetProperty("list").GetArrayLength()));
        page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/role/page?pageNo=&pageSize=-1", adminToken));
        Assert.Equal((roles, (int)roles), (page.GetProperty("total").GetInt64(), page.GetProperty("list").GetArrayLength()));
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Get, "/system/role/page?pageNo=", adminToken));
        Assert.Equal(roles, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/role/page?name=%20%09&pageSize=100", adminToken))
            .GetProperty("total").GetInt64());
        // 操作日志分页带 @Valid
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/operate-log/page?pageNo=1&pageSize=0", adminToken), "每页条数最小值为 1");
    }
}
