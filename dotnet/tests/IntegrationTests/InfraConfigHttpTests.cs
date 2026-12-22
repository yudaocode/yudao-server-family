using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// Infra 参数配置的 HTTP 契约。断言来源（Java 9be291b8）：ConfigController（get-value-by-key 只需登录，不可见报错）、
/// ConfigServiceImpl（创建固定 type=2，删除拒绝系统内置，id 为 null 的更新不写库）、ConfigMapper#selectPage、
/// ConfigSaveReqVO 的校验文案、ConfigDO 的 @TenantIgnore（各租户共用同一份配置）。
/// </summary>
public sealed class InfraConfigHttpTests(ServerFixture fixture)
{
    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, "/infra/config" + url, token, json, tenantId);

    private static Dictionary<string, object?> Body(string key, params (string Name, object? Value)[] overrides)
    {
        var body = new Dictionary<string, object?> { ["category"] = "it", ["name"] = "it 参数", ["key"] = key, ["value"] = "v1", ["visible"] = true };
        foreach (var (name, value) in overrides)
        {
            body[name] = value;
        }
        return body;
    }

    private Task<long> InsertConfigAsync(string key, int type, bool visible = true, string value = "seed") =>
        AdminSeed.InsertAsync(fixture, "INSERT INTO infra_config (category, type, name, config_key, value, visible) VALUES ('it', @type, 'it 内置', @key, @value, @visible)",
            new { type, key, value, visible });

    private Task<long> DeletedAsync(long id) =>
        AdminSeed.ScalarAsync(fixture, "SELECT deleted + 0 FROM infra_config WHERE id = @id", new { id });

    [Fact]
    public async Task CreateGetUpdatePage()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var key = "it.config." + AdminSeed.Tag();
        var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(key, ("remark", "备注")))).GetInt64();

        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal(["id", "category", "name", "key", "value", "type", "visible", "remark", "createTime"],
            got.EnumerateObject().Select(property => property.Name).ToArray());
        Assert.Equal((id, "it", key, "v1", 2, true, "备注"), (got.GetProperty("id").GetInt64(), got.GetProperty("category").GetString(),
            got.GetProperty("key").GetString(), got.GetProperty("value").GetString(), got.GetProperty("type").GetInt32(),
            got.GetProperty("visible").GetBoolean(), got.GetProperty("remark").GetString()));
        Assert.Equal(JsonValueKind.Number, got.GetProperty("createTime").ValueKind);
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/get?id=999999999", token)).ValueKind);

        // remark 为 null 不写；类型不随请求变
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/update", token, Body(key, ("id", id), ("value", "v2"), ("visible", false), ("type", 1))));
        got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal(("v2", false, "备注", 2), (got.GetProperty("value").GetString(), got.GetProperty("visible").GetBoolean(),
            got.GetProperty("remark").GetString(), got.GetProperty("type").GetInt32()));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE id = @id AND creator = '1' AND updater = '1'", new { id }));

        var page = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/page?pageNo=1&pageSize=10&type=2&key={key[3..]}", token));
        Assert.Equal(1, page.GetProperty("total").GetInt64());
        Assert.Equal(id, page.GetProperty("list")[0].GetProperty("id").GetInt64());
        Assert.Equal(0, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/page?type=1&key={key}", token)).GetProperty("total").GetInt64());
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, "/page?pageNo=1&pageSize=0", token), "每页条数最小值为 1");
        var future = Uri.EscapeDataString("2999-01-01 00:00:00");
        Assert.Equal(0, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/page?key={key}&createTime={future}&createTime={future}", token))
            .GetProperty("total").GetInt64());
    }

    [Fact]
    public async Task KeyUniqueAndMissing()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var key = "it.config." + AdminSeed.Tag();
        var other = "it.config." + AdminSeed.Tag();
        var first = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(key))).GetInt64();
        var second = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(other))).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Post, "/create", token, Body(key)), 1_001_000_002, "参数配置 key 重复");
        Http.AssertError(await CallAsync(HttpMethod.Put, "/update", token, Body(key, ("id", second))), 1_001_000_002, "参数配置 key 重复");
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/update", token, Body(key, ("id", first), ("name", "自己"))));
        Http.AssertError(await CallAsync(HttpMethod.Put, "/update", token, Body("it.none." + AdminSeed.Tag(), ("id", 999_999_999))),
            1_001_000_001, "参数配置不存在");
        // id 为 null：存在校验跳过，key 唯一校验照做，之后不更新任何行
        Http.AssertError(await CallAsync(HttpMethod.Put, "/update", token, Body(key)), 1_001_000_002, "参数配置 key 重复");
        var nobody = "nobody" + AdminSeed.Tag();
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/update", token, Body("it.none." + AdminSeed.Tag(), ("value", nobody))));
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE value = @nobody", new { nobody }));
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/delete?id=999999999", token), 1_001_000_001, "参数配置不存在");
    }

    [Fact]
    public async Task SystemTypeCannotBeDeleted()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var builtin = await InsertConfigAsync("it.builtin." + AdminSeed.Tag(), 1);
        var custom = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body("it.custom." + AdminSeed.Tag()))).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/delete?id={builtin}", token), 1_001_000_003, "不能删除类型为系统内置的参数配置");
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/delete-list?ids={custom},{builtin}", token), 1_001_000_003, "不能删除类型为系统内置的参数配置");
        Assert.Equal((0L, 0L), (await DeletedAsync(custom), await DeletedAsync(builtin)));
        // 空集合：selectByIds 生成 IN () 报系统异常；null 成员匹配不到行；不存在的编号忽略
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, "/delete-list?ids=", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, "/delete-list?ids=,", token));
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/delete-list?ids={custom},999999999", token));
        Assert.Equal(1, await DeletedAsync(custom));
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={custom}", token)).ValueKind);
        var single = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body("it.custom." + AdminSeed.Tag()))).GetInt64();
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/delete?id={single}", token));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE id = @single AND deleted = b'1' AND updater = '1'",
            new { single }));
    }

    [Fact]
    public async Task ValueByKey()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var visibleKey = "it.visible." + AdminSeed.Tag();
        var hiddenKey = "it.hidden." + AdminSeed.Tag();
        await InsertConfigAsync(visibleKey, 2, value: "hello");
        await InsertConfigAsync(hiddenKey, 2, visible: false);
        Assert.Equal("hello", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get-value-by-key?key={visibleKey}", token)).GetString());
        Http.AssertError(await CallAsync(HttpMethod.Get, $"/get-value-by-key?key={hiddenKey}", token), 1_001_000_004, "获取参数配置失败，原因：不允许获取不可见配置");
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/get-value-by-key?key=it.none", token)).ValueKind);
        Http.AssertError(await CallAsync(HttpMethod.Get, "/get-value-by-key", token), 400, "请求参数缺失:key");
        Http.AssertError(await Http.GetAsync(fixture.Client, "/admin-api/infra/config/get-value-by-key?key=x"), 401, "账号未登录");

        // 直接写库留下两条同 key：读取与管理侧查重都走 ConfigMapper#selectByKey（selectOne），多行按系统异常、不改库
        // （33144e8 根因复核收回原先的「查重取第一行」，同 E2E test_infra_config.test_duplicate_key_rows）
        var duplicate = "it.dup." + AdminSeed.Tag();
        var first = await InsertConfigAsync(duplicate, 2, value: "one");
        await InsertConfigAsync(duplicate, 2, value: "two");
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Get, $"/get-value-by-key?key={duplicate}", token));
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/create", token, Body(duplicate)));
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Put, "/update", token, Body(duplicate, ("id", first), ("value", "v3"))));
        Assert.Equal(2L, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE config_key = @duplicate", new { duplicate }));
        Assert.Equal("one", await AdminSeed.ScalarTextAsync(fixture, "SELECT value FROM infra_config WHERE id = @first", new { first }));
    }

    [Fact]
    public async Task CreateWithExplicitId()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var explicitId = await AdminSeed.ScalarAsync(fixture, "SELECT COALESCE(MAX(id), 0) FROM infra_config") + 1000 + Random.Shared.Next(1000);
        var key = "it.explicit." + AdminSeed.Tag();
        if (fixture.IsPostgres)
        {
            // PostgreSQL：Java ConfigDO 为 @KeySequence("infra_config_seq")，MyBatis-Plus 插入前取序列值覆盖请求里的 id，同一编号再建照常成功
            var keys = new[] { key, "it.explicit." + AdminSeed.Tag() };
            var ids = new List<long>();
            foreach (var each in keys)
            {
                var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(each, ("id", explicitId)))).GetInt64();
                Assert.Equal(await AdminSeed.SequenceLastValueAsync(fixture, "infra_config"), id);
                Assert.Equal(each, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={id}", token)).GetProperty("key").GetString());
                ids.Add(id);
            }
            Assert.Equal(ids[0] + 1, ids[1]);
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE id = @explicitId", new { explicitId }));
            var zero = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body("it.explicit." + AdminSeed.Tag(), ("id", 0)))).GetInt64();
            Assert.Equal(ids[1] + 1, zero);
            AdminSeed.Evidence($"infra_config explicit={explicitId} ids={ids[0]},{ids[1]} id0={zero}");
            return;
        }
        if (fixture.IsSqlServer)
        {
            // SQL Server 的自增列不接受请求编号（IDENTITY_INSERT 为 OFF）：系统异常、不写入；编号 0 与不带一样自增
            AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/create", token, Body(key, ("id", explicitId))));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE id = @explicitId OR config_key = @key",
                new { explicitId, key }));
            var generated = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(key, ("id", 0)))).GetInt64();
            Assert.Equal(key, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={generated}", token)).GetProperty("key").GetString());
            return;
        }
        Assert.Equal(explicitId, Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body(key, ("id", explicitId)))).GetInt64());
        Assert.Equal(key, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={explicitId}", token)).GetProperty("key").GetString());
        // 主键冲突按系统异常
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, "/create", token, Body("it.explicit." + AdminSeed.Tag(), ("id", explicitId))));
        // id 为 0 与不带一样自增
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, Body("it.explicit." + AdminSeed.Tag(), ("id", 0)))).GetInt64() > explicitId);
    }

    [Fact]
    public async Task FieldValidation()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var key = "it.config." + AdminSeed.Tag();
        var cases = new (Dictionary<string, object?> Body, string Message)[]
        {
            (Body(key, ("category", "")), "参数分组不能为空"),
            (Body(key, ("category", new string('x', 51))), "参数名称不能超过 50 个字符"),
            (Body(key, ("name", " ")), "参数名称不能为空"),
            (Body(key, ("key", new string('k', 101))), "参数键名长度不能超过 100 个字符"),
            (Body(key, ("value", new string('v', 501))), "参数键值长度不能超过 500 个字符"),
            (Body(key, ("visible", null)), "是否可见不能为空"),
        };
        foreach (var (body, message) in cases)
        {
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/create", token, body), message);
        }
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM infra_config WHERE config_key = @key", new { key }));
    }

    [Fact]
    public async Task ValidationBeforePermissionAndSharedAcrossTenants()
    {
        var tenant = await AdminSeed.CreateTenantAsync(fixture);
        var (_, _, token) = await AdminSeed.GrantedUserAsync(fixture, tenant, ["infra:config:query"]);
        var key = "it.config." + AdminSeed.Tag();
        AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Post, "/create", token, Body(key, ("value", "")), tenant), "参数键值不能为空");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/create", token, Body(key), tenant), 403, "没有该操作权限");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/delete", token, tenantId: tenant), 400, "请求参数缺失:id");
        Http.AssertError(await CallAsync(HttpMethod.Delete, "/delete?id=1", token, tenantId: tenant), 403, "没有该操作权限");

        // infra_config 忽略租户：根租户创建的配置，其它租户有查询权限即可看到
        var admin = await AdminSeed.AdminTokenAsync(fixture);
        var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", admin, Body(key, ("value", "shared")))).GetInt64();
        Assert.Equal("shared", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={id}", token, tenantId: tenant)).GetProperty("value").GetString());
        Assert.Equal("shared", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get-value-by-key?key={key}", token, tenantId: tenant)).GetString());
    }
}
