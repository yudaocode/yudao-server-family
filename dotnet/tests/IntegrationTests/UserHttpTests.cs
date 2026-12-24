using System.Text.Json;
using Xunit;
using Yudao.Framework.Excel;

namespace Yudao.IntegrationTests;

/// <summary>
/// System 用户管理与个人中心的 HTTP 契约：增删改查与操作日志（字段差异含部门名、岗位名、性别标签）、用户岗位同步、禁用与删除时吊销令牌
/// （数据库与 Redis 缓存）、管理员保护、账号额度、部门数据范围、两租户隔离、权限码与参数位置。
/// 断言来源（Java 9be291b8）：AdminUserServiceImpl、UserController、UserProfileController、OAuth2TokenServiceImpl#removeAdminUserTokens、
/// LogRecordConstants 与 mzt-biz-log 默认差异模板。
/// </summary>
public sealed class UserHttpTests(ServerFixture fixture)
{
    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, json, tenantId);

    private static long[] Longs(JsonElement array) => [.. array.EnumerateArray().Select(item => item.GetInt64())];

    private static long[] Ids(JsonElement list) => [.. list.EnumerateArray().Select(item => item.GetProperty("id").GetInt64())];

    private async Task<List<string>> OperateLogsAsync(long tenantId, long bizId)
    {
        var rows = await fixture.Db.Create().Ado.SqlQueryAsync<string>(
            fixture.Sql("SELECT CONCAT(sub_type, '|', action) FROM system_operate_log WHERE tenant_id = @tenantId AND type = 'SYSTEM 用户' AND biz_id = @bizId ORDER BY id"),
            new { tenantId, bizId });
        return rows;
    }

    private Task<long> CreatePostAsync(long tenantId, string name, int status = 0) =>
        AdminSeed.InsertAsync(fixture, "INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES (@code, @name, 0, @status, @tenantId)",
            new { code = "it_" + AdminSeed.Tag(), name, status, tenantId });

    private Task<JsonElement> PermissionInfoAsync(string token, long tenantId = 1) =>
        Http.SendAsync(fixture.Client, HttpMethod.Get, "/admin-api/system/auth/get-permission-info", null, tenantId, token);

    [Fact]
    public async Task ImportReadsMultipartFileAndUpdateSupportTogether()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var username = "xim" + AdminSeed.Tag();
        var book = XlsxWriter.Write("用户列表", ["登录名称", "用户名称"], [[ExcelCell.OfText(username), ExcelCell.OfText("导入用户")]]);
        async Task<JsonElement> ImportAsync(string query = "", string? field = null)
        {
            using var form = new MultipartFormDataContent { { new ByteArrayContent(book), "file", "users.xlsx" } };
            if (field is not null)
            {
                form.Add(new StringContent(field), "updateSupport");
            }
            return Http.AssertSuccess(await Http.SendAsync(fixture.Client, HttpMethod.Post, "/admin-api/system/user/import" + query, form, 1, token));
        }

        Assert.Equal(username, (await ImportAsync()).GetProperty("createUsernames")[0].GetString());
        Assert.Equal("用户账号已经存在", (await ImportAsync()).GetProperty("failureUsernames").GetProperty(username).GetString());
        Assert.Equal(username, (await ImportAsync(field: "true")).GetProperty("updateUsernames")[0].GetString());
        Assert.Equal(username, (await ImportAsync("?updateSupport=1", "false")).GetProperty("updateUsernames")[0].GetString());
    }

    /// <summary>导入的账号在库里已有多行时按系统异常（Java selectOne），同一批里先插入的用户一并回滚。</summary>
    [Fact]
    public async Task ImportRollsBackWhenTheUsernameIsDuplicated()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var (created, duplicated) = ("xic" + suffix, "xid" + suffix);
        for (var i = 0; i < 2; i++)
        {
            await AdminSeed.InsertAsync(fixture, "INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES (@duplicated, '', '重名', 0, 1)",
                new { duplicated });
        }
        var book = XlsxWriter.Write("用户列表", ["登录名称", "用户名称"],
            [[ExcelCell.OfText(created), ExcelCell.OfText("新用户")], [ExcelCell.OfText(duplicated), ExcelCell.OfText("改名")]]);
        using var form = new MultipartFormDataContent { { new ByteArrayContent(book), "file", "users.xlsx" }, { new StringContent("true"), "updateSupport" } };
        AdminSeed.AssertSystemError(await Http.SendAsync(fixture.Client, HttpMethod.Post, "/admin-api/system/user/import", form, 1, token));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE username = @created", new { created }));
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE username = @duplicated AND nickname = '重名'",
            new { duplicated }));
    }

    /// <summary>导入请求没有名为 file 的文件部件时按系统异常（Java 参数解析抛的异常没有专门处理）；未登录、没有权限照常拒绝。</summary>
    [Fact]
    public async Task ImportWithoutFileIsSystemError()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        Task<JsonElement> ImportAsync(object body, string? caller) =>
            Http.SendAsync(fixture.Client, HttpMethod.Post, "/admin-api/system/user/import", body, 1, caller);

        using var text = new MultipartFormDataContent { { new StringContent("x"), "other" } };
        using var unnamed = new MultipartFormDataContent { { new StringContent("x"), "file" } };
        using var renamed = new MultipartFormDataContent { { new ByteArrayContent([1]), "files", "users.xlsx" } };
        foreach (var body in new object[] { text, unnamed, renamed, new { } })
        {
            AdminSeed.AssertSystemError(await ImportAsync(body, token));
        }

        using var anonymous = new MultipartFormDataContent { { new StringContent("x"), "other" } };
        Http.AssertError(await ImportAsync(anonymous, null), 401, "账号未登录");
        var (_, _, plain) = await AdminSeed.GrantedUserAsync(fixture, 1, ["system:user:query"]);
        using var denied = new MultipartFormDataContent { { new ByteArrayContent([1]), "file", "users.xlsx" } };
        Http.AssertError(await ImportAsync(denied, plain), 403, "没有该操作权限");
    }

    [Fact]
    public async Task CrudSyncsPostsAndWritesOperateLogsAfterCommit()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var deptA = await AdminSeed.CreateDeptAsync(fixture, 1, "it 部门A " + suffix);
        var deptB = await AdminSeed.CreateDeptAsync(fixture, 1, "it 部门B " + suffix);
        var postA = await CreatePostAsync(1, "it 岗位A " + suffix);
        var postB = await CreatePostAsync(1, "it 岗位B " + suffix);
        var postC = await CreatePostAsync(1, "it 岗位C " + suffix);
        var username = "itu" + suffix;
        var nickname = "it 用户 " + suffix;
        var userId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create", token, new
        {
            username,
            nickname,
            password = "pass1234",
            deptId = deptA,
            postIds = new[] { postB, postA, postB },
            sex = 1,
            remark = "备注",
        })).GetInt64();

        // 账号、邮箱、手机号唯一；岗位 null 成员与停用岗位；参数校验
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/user/create", token, new { username, nickname = "x", password = "pass1234" }),
            1_002_003_000, "用户账号已经存在");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username = "x" + username, nickname = "x", password = "pass1234", postIds = new long?[] { postA, null } }), 1_002_005_000, "当前岗位不存在");
        var disabledPost = await CreatePostAsync(1, "it 停用岗位 " + suffix, 1);
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username = "x" + username, nickname = "x", password = "pass1234", postIds = new[] { disabledPost } }),
            1_002_005_001, $"岗位(it 停用岗位 {suffix}) 不处于开启状态，不允许选择");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/user/create", token, new { username = "x" + username, nickname = "x" }),
            "密码不能为空");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username = "x" + username, nickname = "x", password = "pass1234", mobile = "12345678901" }), "手机号格式不正确");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username = "a_b" + suffix, nickname = "x", password = "pass1234" }), "用户账号由 数字、字母 组成");

        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/get?id={userId}", token));
        Assert.Equal((username, 0, "it 部门A " + suffix), (got.GetProperty("username").GetString(), got.GetProperty("status").GetInt32(),
            got.GetProperty("deptName").GetString()));
        Assert.Equal(new[] { postA, postB }.Order(), Longs(got.GetProperty("postIds")).Order());
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_user_post WHERE user_id = @userId AND deleted = b'0' AND creator = '1' AND tenant_id = 1", new { userId }));
        // 未传的可空列取列默认值（MyBatis-Plus 插入不写 null），密码按 BCrypt 强度 4 编码
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_users WHERE id = @userId AND email = '' AND mobile = '' AND avatar = '' AND password LIKE '$2a$04$%'",
            new { userId }));

        // 更新：不改密码；岗位按差集增删；差异按属性名排序，部门、岗位、性别显示名称；未传的备注按「删除了」记录（列不改）
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/update", token, new
        {
            id = userId,
            username,
            nickname = nickname + "改",
            deptId = deptB,
            postIds = new[] { postA, postC },
            sex = 2,
            password = "zzzz",
            email = "",
            mobile = "",
            avatar = "",
        })).GetBoolean());
        Assert.Equal([postA, postC], (await fixture.Db.Create().Ado.SqlQueryAsync<long>(
            fixture.Sql("SELECT post_id FROM system_user_post WHERE user_id = @userId AND deleted = b'0' ORDER BY post_id"), new { userId },
            TestContext.Current.CancellationToken)).ToArray());
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_user_post WHERE user_id = @userId AND post_id = @postB AND deleted = b'1' AND updater = '1'", new { userId, postB }));
        var (_, userToken, _, _) = await Http.LoginAsync(fixture.Client, username, "pass1234");
        Http.AssertSuccess(await PermissionInfoAsync(userToken));

        // 重置密码写日志；删除写日志并清理用户角色、岗位
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/update-password", token, new { id = userId, password = "word5678" }))
            .GetBoolean());
        await Http.LoginAsync(fixture.Client, username, "word5678");
        await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (@userId, 2, 1)", new { userId });
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/user/delete?id={userId}", token)).GetBoolean());
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/user/delete?id={userId}", token), 1_002_003_003, "用户不存在");
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT (SELECT COUNT(*) FROM system_user_role WHERE user_id = @userId AND deleted = b'0') + " +
            "(SELECT COUNT(*) FROM system_user_post WHERE user_id = @userId AND deleted = b'0')", new { userId }));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_users WHERE id = @userId AND deleted = b'1' AND updater = '1'", new { userId }));

        var renamed = nickname + "改";
        Assert.Equal(
            [
                $"创建用户|创建了用户【{nickname}】",
                $"更新用户|更新了用户【{nickname}】: 【部门】从【it 部门A {suffix}】修改为【it 部门B {suffix}】；【用户昵称】从【{nickname}】修改为【{renamed}】；" +
                    $"【岗位】添加了【it 岗位C {suffix}】删除了【it 岗位B {suffix}】；删除了【备注】：【备注】；【用户性别】从【男】修改为【女】",
                $"重置用户密码|重置了用户【{renamed}】的密码",
                $"删除用户|删除了用户【{renamed}】",
            ],
            await OperateLogsAsync(1, userId));
    }

    /// <summary>
    /// 修改用户不带 id（Java AdminUserServiceImpl#updateUser，VO 的 id 没有 @NotNull，但要求带密码）：账号已被占用时报已存在；只带岗位时
    /// 每次都写入 user_id 为 0 的关联行并返回成功；昵称或头像不为 null 时按系统异常，岗位一起回滚；其余返回成功、没有写入。都没有操作日志。
    /// </summary>
    [Fact]
    public async Task UpdateWithoutIdFollowsJava()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var username = "itni" + suffix;
        var postA = await CreatePostAsync(1, "it 无编号A " + suffix);
        var postB = await CreatePostAsync(1, "it 无编号B " + suffix);
        Task<JsonElement> UpdateAsync(object json) => CallAsync(HttpMethod.Put, "/system/user/update", token, json);

        AdminSeed.AssertInvalid(await UpdateAsync(new { username }), "密码不能为空");
        Http.AssertError(await UpdateAsync(new { username = "admin", password = "pass1234" }), 1_002_003_000, "用户账号已经存在");
        Task<long> PostRowsAsync() => AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_user_post WHERE user_id = 0 AND post_id IN (@postA, @postB) AND creator = '1' AND tenant_id = 1 AND deleted = b'0'",
            new { postA, postB });
        try
        {
            foreach (var rows in new[] { 2, 4 })
            {
                Assert.True(Http.AssertSuccess(await UpdateAsync(new { username, password = "pass1234", postIds = new[] { postB, postA } })).GetBoolean());
                Assert.Equal(rows, await PostRowsAsync());
            }
            AdminSeed.AssertSystemError(await UpdateAsync(new { username, password = "pass1234", postIds = new[] { postA }, nickname = "无编号" }));
            AdminSeed.AssertSystemError(await UpdateAsync(new { username, password = "pass1234", postIds = new[] { postA }, avatar = "" }));
            AdminSeed.AssertSystemError(await UpdateAsync(new { username, password = "pass1234", nickname = "" }));
            Assert.True(Http.AssertSuccess(await UpdateAsync(new { username, password = "pass1234", postIds = Array.Empty<long>() })).GetBoolean());
            Assert.True(Http.AssertSuccess(await UpdateAsync(new { username, password = "pass1234" })).GetBoolean());
            // 岗位的全部关联行都是 user_id 为 0 的那 4 行：失败的请求没有留下行，空岗位也没有删除
            Assert.Equal(4, await PostRowsAsync());
            Assert.Equal(4, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_user_post WHERE post_id IN (@postA, @postB)", new { postA, postB }));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE username = @username", new { username }));
            Assert.Empty(await OperateLogsAsync(1, 0));
        }
        finally
        {
            await AdminSeed.ExecuteAsync(fixture, "DELETE FROM system_user_post WHERE post_id IN (@postA, @postB)", new { postA, postB });
        }
    }

    [Fact]
    public async Task DisableAndDeleteRevokeTokensAndProtectAdmins()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var username = "itrv" + suffix;
        var userId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username, nickname = "吊销" + suffix, password = "pass1234" })).GetInt64();
        var (_, accessToken, refreshToken, _) = await Http.LoginAsync(fixture.Client, username, "pass1234");
        var redis = fixture.Redis.GetDatabase();
        Assert.True(await redis.KeyExistsAsync("oauth2_access_token:" + accessToken));

        // 禁用：同一事务吊销访问令牌、刷新令牌，提交后删缓存
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { id = userId, status = 1 })).GetBoolean());
        Http.AssertError(await PermissionInfoAsync(accessToken), 401, "账号未登录");
        Assert.False(await redis.KeyExistsAsync("oauth2_access_token:" + accessToken));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture,
            "SELECT (SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = @userId AND user_type = 2 AND deleted = b'0') + " +
            "(SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = @userId AND user_type = 2 AND deleted = b'0')", new { userId }));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE refresh_token = @refreshToken AND deleted = b'1' AND updater = '1'", new { refreshToken }));
        Http.AssertError(await Http.PostAsync(fixture.Client, "/admin-api/system/auth/login", new { username, password = "pass1234" }),
            1_002_000_001, "登录失败，账号被禁用");

        // 启用后重新登录；删除时同样吊销
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { id = userId, status = 0 }));
        (_, accessToken, _, _) = await Http.LoginAsync(fixture.Client, username, "pass1234");
        Http.AssertSuccess(await PermissionInfoAsync(accessToken));
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/user/delete-list?ids={userId}", token)).GetBoolean());
        Http.AssertError(await PermissionInfoAsync(accessToken), 401, "账号未登录");

        // 超级管理员、租户管理员不能禁用或删除；批删 null 成员整体回滚
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { id = 1, status = 1 }),
            1_002_003_012, "超级管理员或租户管理员账号不能禁用");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/user/delete?id=1", token), 1_002_003_013, "超级管理员或租户管理员账号不能删除");
        var other = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create", token,
            new { username = "itnd" + suffix, nickname = "批删" + suffix, password = "pass1234" })).GetInt64();
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, $"/system/user/delete-list?ids={other},,", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE id = @other AND deleted = b'0'", new { other }));
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/user/delete-list?ids={other},1", token), 1_002_003_013, "超级管理员或租户管理员账号不能删除");
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/system/user/delete-list?ids=", token)).GetBoolean());
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { id = other, status = 3 }),
            "修改状态必须是 [0, 1]");
        // 批量删除没有操作日志
        Assert.Equal(["创建用户|创建了用户【吊销" + suffix + "】"], await OperateLogsAsync(1, userId));
    }

    [Fact]
    public async Task DataScopeTenantsAndAccountCount()
    {
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var dept = await AdminSeed.CreateDeptAsync(fixture, tenantId, "it 本部门");
        var child = await AdminSeed.CreateDeptAsync(fixture, tenantId, "it 子部门", dept);
        var otherDept = await AdminSeed.CreateDeptAsync(fixture, tenantId, "it 其它部门");
        string[] permissions = ["system:user:query", "system:user:create", "system:user:update", "system:user:delete"];
        var (selfId, _, selfToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, permissions, dataScope: 5, deptId: dept);
        var (allId, _, allToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, permissions, dataScope: 1, deptId: dept);
        var inChild = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_users (username, password, nickname, dept_id, status, tenant_id) VALUES (@username, '', '子部门用户', @child, 0, @tenantId)",
            new { username = "itch" + AdminSeed.Tag(), child, tenantId });
        var otherName = "itot" + AdminSeed.Tag();
        var inOther = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_users (username, password, nickname, dept_id, status, tenant_id) VALUES (@otherName, '', '其它部门用户', @otherDept, 0, @tenantId)",
            new { otherName, otherDept, tenantId });

        // 仅本人：分页、详情、更新、删除只作用于自己；更新范围外的用户照常成功但不改
        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=1&pageSize=50", selfToken, tenantId: tenantId));
        Assert.Equal([selfId], Ids(page.GetProperty("list")));
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/get?id={inOther}", selfToken, tenantId: tenantId))
            .ValueKind);
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/user/delete?id={inOther}", selfToken, tenantId: tenantId), 1_002_003_003, "用户不存在");
        // 范围外用户先有一个岗位、一个角色：修改照 Java 返回成功，带范围的 UPDATE 不改用户行，但岗位关联照常改、记操作日志
        // （AdminUserServiceImpl#updateUser 不看 UPDATE 行数；33144e8 根因复核收回原先的收紧）；批量删除只清理实际删到的用户（保留的收紧）
        var postKeep = await AdminSeed.InsertAsync(fixture, "INSERT INTO system_post (name, code, sort, status, tenant_id) VALUES (@name, @name, 0, 0, @tenantId)",
            new { name = "it 保留 " + AdminSeed.Tag(), tenantId });
        var postNew = await AdminSeed.InsertAsync(fixture, "INSERT INTO system_post (name, code, sort, status, tenant_id) VALUES (@name, @name, 0, 0, @tenantId)",
            new { name = "it 越权 " + AdminSeed.Tag(), tenantId });
        await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_user_post (user_id, post_id, tenant_id) VALUES (@inOther, @postKeep, @tenantId)", new { inOther, postKeep, tenantId });
        var otherRole = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES ('it 保留角色', @code, 0, 1, '', 0, 2, @tenantId)",
            new { code = "keep_" + AdminSeed.Tag(), tenantId });
        await AdminSeed.ExecuteAsync(fixture, "INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (@inOther, @otherRole, @tenantId)", new { inOther, otherRole, tenantId });
        Task<string> RelationsAsync() => fixture.Db.Create().Ado.GetStringAsync(
            fixture.Sql("SELECT CONCAT((SELECT GROUP_CONCAT(post_id ORDER BY post_id) FROM system_user_post WHERE user_id = @inOther AND deleted = b'0'), '|', " +
            "(SELECT GROUP_CONCAT(role_id ORDER BY role_id) FROM system_user_role WHERE user_id = @inOther AND deleted = b'0'))"), new { inOther });
        var relations = $"{postKeep}|{otherRole}";
        Assert.Equal(relations, await RelationsAsync());
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/update", selfToken,
            new { id = inOther, username = otherName, nickname = "越权改名", postIds = new[] { postNew } }, tenantId));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE id = @inOther AND nickname = '越权改名'", new { inOther }));
        relations = $"{postNew}|{otherRole}";
        Assert.Equal(relations, await RelationsAsync());
        Assert.Single(await OperateLogsAsync(tenantId, inOther));
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/user/delete-list?ids={inOther}", selfToken, tenantId: tenantId)).GetBoolean());
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE id = @inOther AND deleted = b'0'", new { inOther }));
        Assert.Equal(relations, await RelationsAsync());

        // 自定义部门、本部门、本部门及以下：用户分页按部门范围过滤（三个用户都在「本部门」）；
        // 自定义范围照 Java getDeptDataPermission 另加用户自己所在的部门
        var (customId, customRole, customToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, permissions, dataScope: 2, deptId: dept);
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope_dept_ids = @ids WHERE id = @customRole", new { ids = $"[{otherDept}]", customRole });
        var (deptOnlyId, _, deptOnlyToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, permissions, dataScope: 3, deptId: dept);
        var (deptChildId, _, deptChildToken) = await AdminSeed.GrantedUserAsync(fixture, tenantId, permissions, dataScope: 4, deptId: dept);
        async Task<long[]> PageIdsAsync(string scopedToken) =>
            [.. Ids(Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=1&pageSize=50", scopedToken, tenantId: tenantId)).GetProperty("list")).Order()];
        long[] inDept = [.. new[] { selfId, allId, customId, deptOnlyId, deptChildId }.Order()];
        Assert.Equal(inDept.Append(inOther).Order().ToArray(), await PageIdsAsync(customToken));
        Assert.Equal(inDept, await PageIdsAsync(deptOnlyToken));
        Assert.Equal(inDept.Append(inChild).Order().ToArray(), await PageIdsAsync(deptChildToken));

        // 全部数据：按部门筛选包含子部门；按角色筛选
        page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/page?pageNo=1&pageSize=50&deptId={dept}", allToken, tenantId: tenantId));
        Assert.Equal(inDept.Append(inChild).Order(), Ids(page.GetProperty("list")).Order());
        Assert.Equal(0L, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=1&pageSize=50&roleId=999999999", allToken,
            tenantId: tenantId)).GetProperty("total").GetInt64());

        // 两租户：根租户看不到、改不到另一租户的用户；账号在租户内唯一
        var adminToken = await AdminSeed.AdminTokenAsync(fixture);
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/get?id={inOther}", adminToken)).ValueKind);
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/user/update-status", adminToken, new { id = inOther, status = 1 }), 1_002_003_003, "用户不存在");
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create", adminToken, new { username = otherName, nickname = "x", password = "pass1234" }));

        // 账号额度：计数受数据权限约束。这是 Java 同源行为（仅本人范围可突破额度），按兼容保留并登记为已知问题，不是期望的安全语义
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_tenant SET account_count = 4 WHERE id = @tenantId", new { tenantId });
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/user/create", allToken,
            new { username = "itcm" + AdminSeed.Tag(), nickname = "x", password = "pass1234" }, tenantId), 1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(4)！");
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create", selfToken,
            new { username = "itcs" + AdminSeed.Tag(), nickname = "x", password = "pass1234" }, tenantId));
    }

    [Fact]
    public async Task ParametersPermissionsAndProfile()
    {
        var tenantId = await AdminSeed.CreateTenantAsync(fixture);
        var dept = await AdminSeed.CreateDeptAsync(fixture, tenantId, "it 个人部门");
        var (userId, roleId, token) = await AdminSeed.GrantedUserAsync(fixture, tenantId, ["system:post:query"], dataScope: 5, deptId: dept);
        // 参数校验先于权限判定
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { status = 0 }, tenantId), "角色编号不能为空");
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/user/update-status", token, new { id = userId, status = 0 }, tenantId), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=1&pageSize=10", token, tenantId: tenantId), 403, "没有该操作权限");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=0&pageSize=10", token, tenantId: tenantId), "页码最小值为 1");
        // 只要求登录的接口；@RequestParam 只从查询串取
        var simple = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/simple-list?deptId={dept}", token, tenantId: tenantId));
        Assert.Equal([userId], Ids(simple));
        // 部门名的查询同样受数据权限约束：仅本人时 system_dept 条件为 null = null，查不到部门
        Assert.Null(simple[0].GetProperty("deptName").GetString());
        Assert.Equal(0, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/list-by-nickname?nickname=%20", token, tenantId: tenantId))
            .GetArrayLength());
        Http.AssertError(await CallAsync(HttpMethod.Get, "/system/user/list-by-nickname", token, tenantId: tenantId), 400, "请求参数缺失:nickname");
        Assert.Equal(userId, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/get-simple?id={userId}", token, tenantId: tenantId))
            .GetProperty("id").GetInt64());

        // 个人中心：角色、部门；没有岗位时 posts 为 null
        var profile = Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/profile/get", token, tenantId: tenantId));
        Assert.Equal(roleId, profile.GetProperty("roles")[0].GetProperty("id").GetInt64());
        Assert.Equal(dept, profile.GetProperty("dept").GetProperty("id").GetInt64());
        Assert.Equal(JsonValueKind.Null, profile.GetProperty("posts").ValueKind);
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Put, "/system/user/profile/update", token, new { avatar = "not a url" }, tenantId),
            "头像地址格式不正确");
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Put, "/system/user/profile/update", token, new { mobile = "1380000" }, tenantId),
            "手机号长度必须 11 位");
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/profile/update", token,
            new { nickname = "新昵称", avatar = "https://a.example/x.png", mobile = "13800000000" }, tenantId));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_users WHERE id = @userId AND nickname = '新昵称' AND mobile = '13800000000' AND updater = @updater",
            new { userId, updater = userId.ToString(System.Globalization.CultureInfo.InvariantCulture) }));
        Http.AssertError(await CallAsync(HttpMethod.Put, "/system/user/profile/update-password", token,
            new { oldPassword = "wrong1", newPassword = "next1234" }, tenantId), 1_002_003_005, "用户密码校验失败");
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/user/profile/update-password", token,
            new { oldPassword = AdminSeed.Password, newPassword = "next1234" }, tenantId));
    }
}
