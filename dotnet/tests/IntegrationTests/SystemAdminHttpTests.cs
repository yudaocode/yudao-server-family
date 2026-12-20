using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// System 部门、岗位、字典的 HTTP 契约：增删改查与业务校验、两租户隔离、权限码、部门数据范围、查询参数的位置与转换。
/// 断言来源（Java 9be291b8）：DeptServiceImpl、PostServiceImpl、DictTypeServiceImpl、DictDataServiceImpl、
/// PermissionServiceImpl#getDeptDataPermission 与 DeptDataPermissionRule、Spring MVC 的 @RequestParam 绑定与 PageParam 校验。
/// </summary>
public sealed class SystemAdminHttpTests(ServerFixture fixture)
{
    private const string MismatchPrefix = "请求参数类型错误:Method parameter ";

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, json, tenantId);

    private static long[] Ids(JsonElement array) => [.. array.EnumerateArray().Select(item => item.GetProperty("id").GetInt64())];

    [Fact]
    public async Task DeptCrudAndTreeRules()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var parent = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dept/create", token,
            new { name = "父" + suffix, sort = 1, status = 0 })).GetInt64();
        var child = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dept/create", token,
            new { name = "子" + suffix, parentId = parent, sort = 1, status = 0 })).GetInt64();

        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/dept/create", token,
            new { name = "子" + suffix, parentId = parent, sort = 2, status = 0 }), 1_002_004_000, "已经存在该名字的部门");
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/dept/update", token,
            new { id = parent, name = "父" + suffix, parentId = parent, sort = 1, status = 0 }), 1_002_004_004, "不能设置自己为父部门");
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/dept/update", token,
            new { id = parent, name = "父" + suffix, parentId = child, sort = 1, status = 0 }), 1_002_004_007, "不能设置自己的子部门为父部门");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/dept/delete?id={parent}", token), 1_002_004_003, "存在子部门，无法删除");

        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/dept/get?id={child}", token));
        Assert.Equal((child, parent, "子" + suffix),
            (got.GetProperty("id").GetInt64(), got.GetProperty("parentId").GetInt64(), got.GetProperty("name").GetString()));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_dept WHERE id = @child AND creator = '1' AND tenant_id = 1",
            new { child }));

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/dept/delete?id={child}", token)).GetBoolean());
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/dept/delete?id={parent}", token)).GetBoolean());
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/dept/get?id={parent}", token)).ValueKind);
        // 逻辑删除写 updater、update_time
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_dept WHERE id = @parent AND deleted = b'1' AND updater = '1'", new { parent }));
    }

    [Fact]
    public async Task PostCrudPageAndDuplicates()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var body = new { name = "岗位" + suffix, code = "post_" + suffix, sort = 1, status = 0 };
        var postId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/post/create", token, body)).GetInt64();

        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/post/create", token, body with { code = "x" + suffix }),
            1_002_005_002, "已经存在该名字的岗位");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/post/create", token, body with { name = "x" + suffix }),
            1_002_005_003, "已经存在该标识的岗位");
        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/post/page?pageNo=1&pageSize=10&code=post_{suffix}", token));
        Assert.Equal(1L, page.GetProperty("total").GetInt64());
        Assert.Equal([postId], Ids(page.GetProperty("list")));

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/post/update", token,
            new { id = postId, body.name, body.code, body.sort, body.status, remark = "备注" })).GetBoolean());
        Assert.Equal("备注", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/post/get?id={postId}", token))
            .GetProperty("remark").GetString());
        Assert.Contains(postId, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/simple-list", token))));

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/post/delete?id={postId}", token)).GetBoolean());
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/post/delete?id={postId}", token), 1_002_005_000, "当前岗位不存在");
    }

    [Fact]
    public async Task DictTypeAndDataLifecycle()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var dictType = "it_" + suffix;
        var typeId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-type/create", token,
            new { name = "字典" + suffix, type = dictType, status = 0 })).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/dict-type/create", token,
            new { name = "另一个" + suffix, type = dictType, status = 0 }), 1_002_006_004, "已经存在该类型的字典类型");

        var dataId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-data/create", token,
            new { sort = 1, label = "甲", value = "a", dictType, status = 0 })).GetInt64();
        var simple = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dict-data/simple-list", token));
        var item = simple.EnumerateArray().Single(entry => entry.GetProperty("dictType").GetString() == dictType);
        // 插入跳过 null 字段：color_type、css_class 取库默认值空串
        Assert.Equal(("a", "甲", "", ""), (item.GetProperty("value").GetString(), item.GetProperty("label").GetString(),
            item.GetProperty("colorType").GetString(), item.GetProperty("cssClass").GetString()));

        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/dict-type/delete?id={typeId}", token),
            1_002_006_005, "无法删除，该字典类型还有字典数据");
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/dict-data/delete?id={dataId}", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/dict-type/delete?id={typeId}", token));
        // 删除时写入 deleted_time，同类型可以再建
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-type/create", token,
            new { name = "字典" + suffix, type = dictType, status = 0 }));
        // 批量删除：空集合先 selectByIds 生成 IN ()，按系统异常
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, "/system/dict-type/delete-list?ids=", token));
    }

    [Fact]
    public async Task TwoTenantsAreIsolated()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var other = await AdminSeed.CreateTenantAsync(fixture);
        var suffix = AdminSeed.Tag();

        var deptName = "跨租户部门" + suffix;
        var foreignDept = await AdminSeed.CreateDeptAsync(fixture, other, deptName);
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/dept/get?id={foreignDept}", token)).ValueKind);
        Assert.Empty(Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dept/list?name=" + Uri.EscapeDataString(deptName), token))));
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/dept/update", token, new { id = foreignDept, name = "改", sort = 1, status = 0 }),
            1_002_004_002, "当前部门不存在");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/dept/delete?id={foreignDept}", token), 1_002_004_002, "当前部门不存在");
        // 同名部门只在本租户内判重
        var ownDept = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dept/create", token, new { name = deptName, sort = 1, status = 0 }))
            .GetInt64();
        Assert.Equal([ownDept], Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dept/list?name=" + Uri.EscapeDataString(deptName), token))));

        var postName = "跨租户岗位" + suffix;
        var postCode = "two" + suffix;
        var foreignPost = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES (@postCode, @postName, 0, 0, @other)", new { postCode, postName, other });
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/post/get?id={foreignPost}", token)).ValueKind);
        Assert.Equal(0, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/page?name=" + Uri.EscapeDataString(postName), token))
            .GetProperty("total").GetInt64());
        Assert.DoesNotContain(foreignPost, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/simple-list", token))));
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/post/delete?id={foreignPost}", token), 1_002_005_000, "当前岗位不存在");
        // 批量删除按租户条件：另一个租户的行不动
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/post/delete-list?ids={foreignPost}", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_post WHERE id = @foreignPost AND deleted = b'0'", new { foreignPost }));
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/post/create", token, new { name = postName, code = postCode, sort = 0, status = 0 }));

        // 访问别的租户：令牌属于租户 1，请求头换成另一个租户
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/post/page", token, tenantId: other), 403, "您无权访问该租户的数据");
    }

    [Fact]
    public async Task PermissionCodesComeAfterValidation()
    {
        var (_, _, token) = await AdminSeed.GrantedUserAsync(fixture, 1, ["system:post:query"]);
        Assert.Equal(JsonValueKind.Array, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/page", token)).GetProperty("list").ValueKind);
        // 没有 system:post:create：参数校验失败先返回 400，参数合法才轮到 403
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/post/create", token, new { name = " ", code = "c", sort = 1, status = 0 }),
            "岗位名称不能为空");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/post/create", token,
            new { name = "n" + AdminSeed.Tag(), code = "c" + AdminSeed.Tag(), sort = 1, status = 0 }), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete", token), 400, "请求参数缺失:id");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete?id=1", token), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/dept/list", token), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/dict-type/page", token), 403, "没有该操作权限");
        // 只需登录的接口
        Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dept/simple-list", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dict-type/simple-list", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dict-data/simple-list", token));
        // 未登录
        Http.AssertError(await Http.GetAsync(fixture.Client, "/admin-api/system/post/simple-list"), 401, "账号未登录");
    }

    [Fact]
    public async Task DeptDataScopes()
    {
        var suffix = AdminSeed.Tag();
        var tenant = await AdminSeed.CreateTenantAsync(fixture);
        var deptA = await AdminSeed.CreateDeptAsync(fixture, tenant, "A" + suffix);
        var deptA1 = await AdminSeed.CreateDeptAsync(fixture, tenant, "A1" + suffix, deptA);
        var deptB = await AdminSeed.CreateDeptAsync(fixture, tenant, "B" + suffix);
        var (_, roleId, token) = await AdminSeed.GrantedUserAsync(fixture, tenant, ["system:dept:query", "system:dept:delete"], deptId: deptA);

        async Task<long[]> VisibleAsync() =>
            [.. Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/dept/list", token, tenantId: tenant))).Order()];

        var cases = new (int Scope, string DeptIds, long[] Expected)[]
        {
            (1, "", [deptA, deptA1, deptB]),
            // 自定义部门同时包含自己所在部门
            (2, $"[{deptB}]", [deptA, deptB]),
            (3, "", [deptA]),
            (4, "", [deptA, deptA1]),
            // 仅本人：部门表没有用户列，看不到任何部门
            (5, "", []),
        };
        foreach (var (scope, deptIds, expected) in cases)
        {
            await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope = @scope, data_scope_dept_ids = @deptIds WHERE id = @roleId",
                new { scope, deptIds, roleId });
            var visible = await VisibleAsync();
            Assert.Equal(expected.Order().ToArray(), visible);
        }

        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = @roleId", new { roleId });
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/dept/get?id={deptB}", token, tenantId: tenant)).ValueKind);
        // 批量删除先校验每个部门都在数据范围内；null 成员同样不在范围内
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/dept/delete-list?ids={deptB}", token, tenantId: tenant),
            1_002_004_008, $"部门({deptB})不在数据权限范围内，禁止操作");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/dept/delete-list?ids=,", token, tenantId: tenant),
            1_002_004_008, "部门(null)不在数据权限范围内，禁止操作");
        // 空集合不校验范围
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/dept/delete-list?ids=", token, tenantId: tenant));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_dept WHERE id = @deptB AND deleted = b'0'", new { deptB }));
    }

    [Fact]
    public async Task MenuRulesAndRoleMenuCleanup()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var parent = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/menu/create", token,
            new { name = "目录" + suffix, type = 1, sort = 1, parentId = 0, path = "/it-" + suffix, status = 0 })).GetInt64();
        var button = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/menu/create", token,
            new { name = "按钮" + suffix, permission = $"it:{suffix}:btn", type = 3, sort = 1, parentId = parent, status = 0, path = "/x", icon = "i" }))
            .GetInt64();
        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/menu/get?id={button}", token));
        Assert.Equal(("", "", true), (got.GetProperty("path").GetString(), got.GetProperty("icon").GetString(), got.GetProperty("visible").GetBoolean()));
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/menu/create", token,
            new { name = "子" + suffix, type = 2, sort = 1, parentId = button, status = 0 }), 1_002_001_005, "父菜单的类型必须是目录或者菜单");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/menu/delete?id={parent}", token), 1_002_001_004, "存在子菜单，无法删除");

        // 删除菜单只清理当前租户（租户 1）的角色授权
        var other = await AdminSeed.CreateTenantAsync(fixture);
        await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (1, @button, 1), (1, @button, @other)",
            new { button, other });
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/menu/delete?id={button}", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_role_menu WHERE menu_id = @button AND deleted = b'0' AND tenant_id = @other", new { button, other }));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_role_menu WHERE menu_id = @button AND deleted = b'0' AND tenant_id = 1", new { button }));
        // 批量删除含 null 整体回滚
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, $"/system/menu/delete-list?ids={parent},", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_menu WHERE id = @parent AND deleted = b'0'", new { parent }));

        var (_, _, plain) = await AdminSeed.GrantedUserAsync(fixture, 1, ["system:menu:query"]);
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/menu/delete?id={parent}", plain), 403, "没有该操作权限");
        Assert.Contains(parent, Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/menu/list?name=" + suffix, plain))));
    }

    [Fact]
    public async Task RequestParamPositionsAndConversion()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/post/get", token), 400, "请求参数缺失:id");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/post/get?id=abc", token), 400, MismatchPrefix +
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"abc\"");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete-list?ids=1,%20x%20,2", token), 400, MismatchPrefix +
            "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: \"1,x,2\"");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete-list", token), 400, "请求参数缺失:ids");
        // 只看查询串：同名字段放在 JSON 请求体里不算
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete", token, new { id = 1 }), 400, "请求参数缺失:id");
        // 十六进制按 Long.decode
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/get?id=0x7FFFFFFF", token)).ValueKind);

        // 分页参数：校验文案与默认值
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/post/page?pageNo=1&pageSize=0", token), "每页条数最小值为 1");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/post/page?pageSize=201", token), "每页条数最大值为 200");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/post/page?status=x", token), 400,
            "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' for property 'status'; " +
            "For input string: \"x\"");
        Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/post/page", token));
        // 单个 ids= 是空集合：只走 deleteByIds 的批删不写入也成功
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/post/delete-list?ids=", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/dict-data/delete-list?ids=", token));
    }
}
