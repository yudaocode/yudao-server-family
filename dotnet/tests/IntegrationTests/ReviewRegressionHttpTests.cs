using System.Text.Json;
using SqlSugar;
using Xunit;
using Yudao.Framework.Db;

namespace Yudao.IntegrationTests;

/// <summary>
/// 独立验收意见的回归：字典数据 cssClass 可清空、创建保留显式编号与主键冲突、时间范围数组整体转换、角色数据范围的校验顺序、
/// 单连接池下的写入链。断言来源（Java 9be291b8）：DictDataDO#cssClass（updateStrategy = ALWAYS）、各 ServiceImpl 的 insert
/// （MyBatis-Plus 保留请求里的 id，主键冲突落到 GlobalExceptionHandler 兜底）、Spring 6.2.19 WebDataBinder 实测
/// （本轮输出目录 spring-probe/DateArrayProbe.java）、RoleServiceImpl#updateRoleDataScope 先 validateRoleForUpdate。
/// </summary>
public sealed class ReviewRegressionHttpTests(ServerFixture fixture)
{
    private const string A = "2026-01-01 00:00:00";
    private const string B = "2026-01-02 00:00:00";

    /// <summary>VO 里 <c>@DateTimeFormat</c> 写在 <c>@Schema</c> 前面的分页（其余分页先 <c>@Schema</c>）。</summary>
    private static readonly HashSet<string> DateFormatFirstPages =
        ["/system/dict-type/page", "/system/tenant/page", "/system/tenant-package/page", "/infra/api-error-log/page"];

    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null, long tenantId = 1) =>
        AdminSeed.CallAsync(fixture, method, url, token, json, tenantId);

    private Task<string> TextAsync(string sql, object parameters) => fixture.Db.Create().Ado.GetStringAsync(fixture.Sql(sql), parameters);

    private static string Q(string value) => Uri.EscapeDataString(value);

    [Fact]
    public async Task DictDataCssClassIsAlwaysWrittenOnUpdate()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var dictType = "it_css_" + AdminSeed.Tag();
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-type/create", token, new { name = "样式" + dictType, type = dictType, status = 0 }));
        var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-data/create", token,
            new { sort = 1, label = "甲", value = "a", dictType, status = 0, colorType = "primary", cssClass = "old-css" })).GetInt64();
        Task<string> ColumnsAsync() => TextAsync("SELECT CONCAT(IFNULL(css_class, 'NULL'), '|', IFNULL(color_type, 'NULL')) FROM system_dict_data WHERE id = @id", new { id });
        Assert.Equal("old-css|primary", await ColumnsAsync());

        // 省略 cssClass：Java ALWAYS 策略照样写 NULL；colorType 是默认策略，省略时不改
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/dict-data/update", token, new { id, sort = 1, label = "甲", value = "a", dictType, status = 0 }));
        Assert.Equal("NULL|primary", await ColumnsAsync());
        Assert.Equal(JsonValueKind.Null, Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/dict-data/get?id={id}", token)).GetProperty("cssClass").ValueKind);

        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/dict-data/update", token, new { id, sort = 1, label = "甲", value = "a", dictType, status = 0, cssClass = "new-css" }));
        Assert.Equal("new-css|primary", await ColumnsAsync());
        // 显式 null 同样清空
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/system/dict-data/update", token,
            new { id, sort = 1, label = "甲", value = "a", dictType, status = 0, cssClass = (string?)null }));
        Assert.Equal("NULL|primary", await ColumnsAsync());

        // 创建不带 cssClass 时仍取库默认值空串（插入是默认策略，跳过 null）
        var other = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/dict-data/create", token, new { sort = 2, label = "乙", value = "b", dictType, status = 0 })).GetInt64();
        Assert.Equal("", await TextAsync("SELECT css_class FROM system_dict_data WHERE id = @other", new { other }));
    }

    [Fact]
    public async Task CreateKeepsExplicitIdAndRejectsConflict()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var dictType = "it_eid_" + suffix;
        var cases = new (string Table, string Path, Func<int, object?, object> Body, string KeyColumn, Func<int, string> Key)[]
        {
            ("system_dept", "/system/dept/create", (n, id) => new { id, name = $"编号部门{n}{suffix}", sort = 1, status = 0 }, "name", n => $"编号部门{n}{suffix}"),
            ("system_post", "/system/post/create", (n, id) => new { id, name = $"编号岗位{n}{suffix}", code = $"eid{n}{suffix}", sort = 1, status = 0 }, "code", n => $"eid{n}{suffix}"),
            ("system_dict_type", "/system/dict-type/create", (n, id) => new { id, name = $"编号字典{n}{suffix}", type = n == 1 ? dictType : $"{dictType}_{n}", status = 0 },
                "type", n => n == 1 ? dictType : $"{dictType}_{n}"),
            ("system_dict_data", "/system/dict-data/create", (n, id) => new { id, sort = 1, label = "编号" + n, value = $"v{n}", dictType, status = 0 }, "value", n => $"v{n}"),
            ("system_menu", "/system/menu/create", (n, id) => new { id, name = $"编号菜单{n}{suffix}", type = 1, sort = 1, parentId = 0, path = $"/eid{n}{suffix}", status = 0 },
                "name", n => $"编号菜单{n}{suffix}"),
        };
        foreach (var (table, path, body, keyColumn, key) in cases)
        {
            var explicitId = await AdminSeed.ScalarAsync(fixture, $"SELECT COALESCE(MAX(id), 0) FROM {table}") + 1000 + Random.Shared.Next(1000);
            if (fixture.IsPostgres)
            {
                // PostgreSQL：五个 DO 都是 @KeySequence("表_seq")（Java 9be291b8 DeptDO、PostDO、DictTypeDO、DictDataDO、MenuDO），插入前取序列值
                // 覆盖请求里的 id；同一编号、不同业务键再建照常成功，两行都按各自的序列编号写入
                var ids = new List<long>();
                foreach (var n in new[] { 1, 2 })
                {
                    var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(n, explicitId))).GetInt64();
                    Assert.Equal(await AdminSeed.SequenceLastValueAsync(fixture, table), id);
                    Assert.Equal(key(n), await TextAsync($"SELECT {keyColumn} FROM {table} WHERE id = @id", new { id }));
                    ids.Add(id);
                }
                Assert.Equal(ids[0] + 1, ids[1]);
                Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, $"SELECT COUNT(*) FROM {table} WHERE id = @explicitId", new { explicitId }));
                var generated = Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(3, null))).GetInt64();
                Assert.Equal(ids[1] + 1, generated);
                AdminSeed.Evidence($"{table} explicit={explicitId} ids={ids[0]},{ids[1]} generated={generated}");
                continue;
            }
            if (fixture.IsSqlServer)
            {
                // SQL Server 的自增列不接受请求编号（IDENTITY_INSERT 为 OFF）：系统异常、不写入；不带编号照常生成
                AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, path, token, body(1, explicitId)));
                Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, $"SELECT COUNT(*) FROM {table} WHERE id = @explicitId OR {keyColumn} = @k",
                    new { explicitId, k = key(1) }));
                var generated = Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(3, null))).GetInt64();
                Assert.Equal(key(3), await TextAsync($"SELECT {keyColumn} FROM {table} WHERE id = @generated", new { generated }));
                if (table == "system_dict_type")
                {
                    // 字典数据的用例要用这个类型
                    Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(1, null)));
                }
                continue;
            }
            Assert.Equal(explicitId, Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(1, explicitId))).GetInt64());
            Assert.Equal(key(1), await TextAsync($"SELECT {keyColumn} FROM {table} WHERE id = @explicitId", new { explicitId }));
            // 同一编号、不同业务键：主键冲突按系统异常，不改原行、也不插入
            AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Post, path, token, body(2, explicitId)));
            Assert.Equal(key(1), await TextAsync($"SELECT {keyColumn} FROM {table} WHERE id = @explicitId", new { explicitId }));
            Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, $"SELECT COUNT(*) FROM {table} WHERE {keyColumn} = @k", new { k = key(2) }));
            // 不带编号仍由数据库生成
            Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, path, token, body(3, null))).GetInt64() > explicitId, table);
        }
    }

    [Fact]
    public async Task TimeRangeConvertsEveryItemOnEachPage()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        foreach (var (page, name) in new[]
        {
            ("/infra/config/page", "createTime"), ("/system/dict-type/page", "createTime"), ("/system/role/page", "createTime"),
            ("/system/operate-log/page", "createTime"), ("/system/user/page", "createTime"), ("/system/tenant/page", "createTime"),
            ("/system/tenant-package/page", "createTime"), ("/infra/api-access-log/page", "beginTime"), ("/infra/api-error-log/page", "exceptionTime"),
            ("/system/login-log/page", "createTime"),
        })
        {
            var prefix = $"{page}?pageNo=1&pageSize=10&";
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, prefix + $"{name}={Q(A)}&{name}={Q(B)}&{name}=bad", token),
                $"Failed to convert property value of type 'java.lang.String[]' to required type 'java.time.LocalDateTime[]' for property '{name}'; "
                + $"Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [{A}]");
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, prefix + $"{name}={Q($"{A},{B},bad")}", token),
                $"Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime[]' for property '{name}'; "
                + $"Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [{A},{B},bad]");
            // 下标写法的目标类型按 VO 字段的注解声明顺序回显（Spring 6.2.19 实跑 hand_datetime_java_probe.tsv，同 E2E test_system_compat）
            const string schema = "@io.swagger.v3.oas.annotations.media.Schema";
            const string date = "@org.springframework.format.annotation.DateTimeFormat";
            var annotations = DateFormatFirstPages.Contains(page) ? $"{date} {schema}" : $"{schema} {date}";
            AdminSeed.AssertInvalid(await CallAsync(HttpMethod.Get, prefix + $"{name}%5B0%5D={Q(A)}&{name}%5B1%5D={Q(B)}&{name}%5B2%5D=bad", token),
                $"Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property '{name}[2]'; "
                + $"Failed to convert from type [java.lang.String] to type [{annotations} java.time.LocalDateTime] for value [bad]");
            // 下标越界是 BeanWrapper 的非绑定异常
            AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Get, prefix + $"{name}%5B256%5D={Q(A)}", token));
        }

        // 第三项有效时只按前两项过滤
        var key = "it.range." + AdminSeed.Tag();
        Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/infra/config/create", token, new { category = "it", name = "范围", key, value = "v", visible = true }));
        var code = "range_" + AdminSeed.Tag();
        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token, new { name = "范围" + code, code, sort = 1, status = 0 })).GetInt64();
        const string Wide = "createTime=2000-01-01%2000:00:00&createTime=2999-01-01%2000:00:00&createTime=2001-01-01%2000:00:00";
        const string Future = "createTime%5B0%5D=2998-01-01%2000:00:00&createTime%5B1%5D=2999-01-01%2000:00:00&createTime%5B2%5D=2000-01-01%2000:00:00";
        foreach (var (url, expected) in new[]
        {
            ($"/infra/config/page?pageNo=1&pageSize=10&key={key}&{Wide}", 1L), ($"/infra/config/page?pageNo=1&pageSize=10&key={key}&{Future}", 0L),
            ($"/system/role/page?pageNo=1&pageSize=10&code={code}&{Wide}", 1L), ($"/system/role/page?pageNo=1&pageSize=10&code={code}&{Future}", 0L),
            ($"/system/operate-log/page?pageNo=1&pageSize=10&bizId={roleId}&{Wide}", 1L), ($"/system/operate-log/page?pageNo=1&pageSize=10&bizId={roleId}&{Future}", 0L),
        })
        {
            Assert.True(expected == Http.AssertSuccess(await CallAsync(HttpMethod.Get, url, token)).GetProperty("total").GetInt64(), url);
        }
    }

    [Fact]
    public async Task FormBodyParamsOnPutAndDelete()
    {
        // Spring Boot 默认的 FormContentFilter：PUT、PATCH、DELETE 的 x-www-form-urlencoded 表单体合入请求参数，查询串的值在前
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var postId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/post/create", token,
            new { name = "表单岗位" + suffix, code = "fp" + suffix, sort = 1, status = 0 })).GetInt64();
        static FormUrlEncodedContent Form(params (string Key, string Value)[] fields) =>
            new(fields.Select(field => new KeyValuePair<string, string>(field.Key, field.Value)));
        var id = postId.ToString(System.Globalization.CultureInfo.InvariantCulture);

        Http.AssertError(await CallAsync(HttpMethod.Delete, "/system/post/delete?id=999999999", token, Form(("id", id))), 1_002_005_000, "当前岗位不存在");
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_post WHERE id = @postId AND deleted = b'1'", new { postId }));
        // 批量删除的集合参数：查询串与表单的值合并（查询串在前）
        var otherId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/post/create", token,
            new { name = "表单岗位二" + suffix, code = "fq" + suffix, sort = 1, status = 0 })).GetInt64();
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/post/delete-list?ids={otherId}", token, Form(("ids", id)))).GetBoolean());
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_post WHERE id IN (@postId, @otherId) AND deleted = b'1'",
            new { postId, otherId }));

        // PUT 表单：错误日志处理状态
        var marker = "it" + AdminSeed.Tag();
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, $"/infra/config/delete-list?ids=&marker={marker}", token));
        long logId = 0;
        for (var i = 0; i < 100 && logId == 0; i++)
        {
            logId = await AdminSeed.ScalarAsync(fixture, "SELECT COALESCE(MAX(id), 0) FROM infra_api_error_log WHERE request_params LIKE @m",
                new { m = "%" + marker + "%" });
            await Task.Delay(logId == 0 ? 100 : 0, AdminSeed.Ct);
        }
        var logIdText = logId.ToString(System.Globalization.CultureInfo.InvariantCulture);
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/infra/api-error-log/update-status", token, Form(("id", logIdText), ("processStatus", "1"))));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT process_status FROM infra_api_error_log WHERE id = @logId", new { logId }));
        // JSON 体不算请求参数
        Http.AssertError(await CallAsync(HttpMethod.Put, "/infra/api-error-log/update-status", token, new { id = logId, processStatus = 1 }), 400,
            "请求参数缺失:id");
    }

    /// <summary>
    /// 等到服务端的语句（按 SQL 文本匹配）出现在本账号的连接列表里，即已执行到加锁语句、正在等测试事务的锁；
    /// 代替固定等待，慢机器上也不会在服务端还没走到加锁时就放行（同账号的线程不需要 PROCESS 权限即可看到）。
    /// </summary>
    private async Task WaitForBlockedStatementAsync(string sqlLike)
    {
        var deadline = DateTime.UtcNow.AddSeconds(30);
        // PostgreSQL 换成本库 pg_stat_activity 里正在等锁（wait_event_type = 'Lock'）的语句，同账号的会话不需要额外权限即可看到语句文本
        // SQL Server 换成本库 sys.dm_exec_requests 里被其它会话挡住的语句；带参数的批以参数声明开头，匹配时不限定开头
        var sql = fixture.Db.Dialect switch
        {
            DbDialect.PostgreSql => "SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = current_database() "
                + "AND wait_event_type = 'Lock' AND query LIKE @sqlLike",
            DbDialect.SqlServer => "SELECT COUNT(*) FROM sys.dm_exec_requests r CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
                + "WHERE r.session_id <> @@SPID AND r.database_id = DB_ID() AND r.blocking_session_id <> 0 AND t.text LIKE '%' + @sqlLike",
            _ => "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND COMMAND = 'Query' AND INFO LIKE @sqlLike",
        };
        while (await AdminSeed.ScalarAsync(fixture, sql, new { sqlLike }) == 0)
        {
            Assert.True(DateTime.UtcNow < deadline, "服务端语句没有进入等锁：" + sqlLike);
            await Task.Delay(50, AdminSeed.Ct);
        }
    }

    private Task<List<long>> LockPackageSharedAsync(ISqlSugarClient tx, long packageId) =>
        tx.Ado.SqlQueryAsync<long>(fixture.IsSqlServer
            ? "SELECT id FROM system_tenant_package WITH (REPEATABLEREAD, ROWLOCK) WHERE id = @packageId"
            : "SELECT id FROM system_tenant_package WHERE id = @packageId" + (fixture.IsPostgres ? " FOR SHARE" : " LOCK IN SHARE MODE"),
            new { packageId });

    /// <summary>服务端对套餐加写锁的语句特征：SQL Server 用表提示，其余用 FOR UPDATE。</summary>
    private string PackageLockSql => fixture.IsSqlServer ? "%system_tenant_package%XLOCK%" : "%system_tenant_package%FOR UPDATE%";

    private Task<int> InsertTenantAsync(ISqlSugarClient tx, string name, long packageId) =>
        tx.Ado.ExecuteCommandAsync(fixture.Sql("INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) " +
            "VALUES (@name, 'it', 0, '', @packageId, '2099-01-01 00:00:00', 1)"), new { name, packageId });

    [Fact]
    public async Task PackageDeleteWaitsForInFlightTenantAndRechecksUsage()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var packageId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "删套餐" + suffix, status = 0, menuIds = Array.Empty<long>() })).GetInt64();
        Task<JsonElement>? delete = null;
        // 模拟进行中的建租户：对套餐行加共享锁、插入用这个套餐的租户，之后才提交；删除须等它提交，再按已提交的租户判定在用
        await fixture.Db.InTransactionAsync(async tx =>
        {
            await LockPackageSharedAsync(tx, packageId);
            delete = CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete?id={packageId}", token);
            await WaitForBlockedStatementAsync(PackageLockSql);
            Assert.False(delete.IsCompleted, "删除应等待套餐行上的共享锁");
            await InsertTenantAsync(tx, "it-pkgdel-" + suffix, packageId);
            return true;
        }, System.Data.IsolationLevel.ReadCommitted);
        Http.AssertError(await delete!, 1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_tenant_package WHERE id = @packageId AND deleted = b'0'",
            new { packageId }));
    }

    [Fact]
    public async Task PackageDeleteListWaitsForInFlightTenantAndRejectsWholeBatch()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var spare = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "批删甲" + suffix, status = 0, menuIds = Array.Empty<long>() })).GetInt64();
        var used = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "批删乙" + suffix, status = 0, menuIds = Array.Empty<long>() })).GetInt64();
        Task<JsonElement>? delete = null;
        // 批量删除按编号升序加写锁：第二个套餐上有进行中的建租户（共享锁），删除等它提交后复查，整批拒绝，第一个也不删
        await fixture.Db.InTransactionAsync(async tx =>
        {
            await LockPackageSharedAsync(tx, used);
            delete = CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete-list?ids={spare},{used}", token);
            await WaitForBlockedStatementAsync(PackageLockSql);
            Assert.False(delete.IsCompleted, "批量删除应等待套餐行上的共享锁");
            await InsertTenantAsync(tx, "it-pkgdl-" + suffix, used);
            return true;
        }, System.Data.IsolationLevel.ReadCommitted);
        Http.AssertError(await delete!, 1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_tenant_package WHERE id IN (@spare, @used) AND deleted = b'0'", new { spare, used }));
    }

    private Task<List<int>> LockErrorLogAsync(ISqlSugarClient tx, long logId) =>
        tx.Ado.SqlQueryAsync<int>(fixture.IsSqlServer
            ? "SELECT process_status FROM infra_api_error_log WITH (UPDLOCK, ROWLOCK) WHERE id = @logId"
            : "SELECT process_status FROM infra_api_error_log WHERE id = @logId FOR UPDATE", new { logId });

    private static Task<int> MarkErrorLogIgnoredAsync(ISqlSugarClient tx, long logId) =>
        tx.Ado.ExecuteCommandAsync("UPDATE infra_api_error_log SET process_status = 2 WHERE id = @logId", new { logId });

    [Fact]
    public async Task ErrorLogProcessStatusUpdateIsConditional()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var logId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO infra_api_error_log (trace_id, application_name, request_method, request_url, request_params, user_ip, user_agent, " +
            "exception_time, exception_message, exception_root_cause_message, exception_stack_trace, exception_class_name, exception_file_name, " +
            "exception_method_name, exception_line_number, process_status, tenant_id) " +
            "VALUES ('', 'it', 'GET', '/it', '', '', '', NOW(), '', '', '', '', '', '', 0, 0, 1)");
        Task<JsonElement>? update = null;
        // 另一处理方先锁住这一行、改成已忽略再提交：本请求的先查（非锁定读）看到未处理，条件更新等锁释放后匹配 0 行，
        // 报「已处理」而不覆盖对方的结果（Java 先查后写会覆盖）
        await fixture.Db.InTransactionAsync(async tx =>
        {
            await LockErrorLogAsync(tx, logId);
            update = CallAsync(HttpMethod.Put, $"/infra/api-error-log/update-status?id={logId}&processStatus=1", token);
            // 服务端先做非锁定读（看到未处理），再执行条件 UPDATE 等行锁：等到 UPDATE 出现在连接列表里才放行
            await WaitForBlockedStatementAsync("UPDATE%infra_api_error_log%");
            Assert.False(update.IsCompleted, "处理状态更新应等待行锁");
            await MarkErrorLogIgnoredAsync(tx, logId);
            return true;
        }, System.Data.IsolationLevel.ReadCommitted);
        Http.AssertError(await update!, 1_001_002_001, "API 错误日志已处理");
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture, "SELECT process_status FROM infra_api_error_log WHERE id = @logId", new { logId }));
    }

    [Fact]
    public async Task HistoricalNullMembersAreKeptInResponses()
    {
        // 库里已有的 JSON 集合列含 null 成员（Java 曾经能存进去）：响应照 Java HashSet 输出 null（哈希 0，排在 0 号桶），重复成员去掉
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var packageId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create", token,
            new { name = "历史套餐" + suffix, status = 0, menuIds = Array.Empty<long>() })).GetInt64();
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_tenant_package SET menu_ids = '[5,null,3,null]' WHERE id = @packageId", new { packageId });
        Assert.Equal("[null,3,5]", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/tenant-package/get?id={packageId}", token))
            .GetProperty("menuIds").GetRawText());

        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token,
            new { name = "历史角色" + suffix, code = "hr_" + suffix, sort = 1, status = 0 })).GetInt64();
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope = 2, data_scope_dept_ids = '[7,null]' WHERE id = @roleId", new { roleId });
        Assert.Equal("[null,7]", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/role/get?id={roleId}", token))
            .GetProperty("dataScopeDeptIds").GetRawText());

        var (userId, _, _) = await AdminSeed.GrantedUserAsync(fixture, 1, []);
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_users SET post_ids = '[2,null]' WHERE id = @userId", new { userId });
        Assert.Equal("[null,2]", Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/system/user/get?id={userId}", token))
            .GetProperty("postIds").GetRawText());
    }

    [Fact]
    public async Task RoleDataScopeValidatesRoleBeforeNullMembers()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var suffix = AdminSeed.Tag();
        var builtIn = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token, new { name = "内置" + suffix, code = "bi_" + suffix, sort = 1, status = 0 })).GetInt64();
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET type = 1, data_scope = 1, data_scope_dept_ids = '[7]' WHERE id = @builtIn", new { builtIn });
        var custom = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", token, new { name = "自定义" + suffix, code = "cu_" + suffix, sort = 1, status = 0 })).GetInt64();
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope = 1, data_scope_dept_ids = '[7]' WHERE id = @custom", new { custom });
        Task<string> ScopeAsync(long id) => TextAsync("SELECT CONCAT(data_scope, '|', data_scope_dept_ids) FROM system_role WHERE id = @id", new { id });
        object Body(long roleId, long?[] ids) => new { roleId, dataScope = 2, dataScopeDeptIds = ids };

        // 空集合与含 null 的结果一致：先报角色不存在、内置角色
        foreach (var ids in new[] { Array.Empty<long?>(), new long?[] { null }, new long?[] { 3, null } })
        {
            Http.AssertError(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token, Body(999_999_999_999L, ids)), 1_002_002_000, "角色不存在");
            Http.AssertError(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token, Body(builtIn, ids)), 1_002_002_003, "不能操作类型为系统内置的角色");
        }
        // 有效的自定义角色含 null：照 Java 把 null 存进 JSON 列（RoleDO 的 Set<Long> 由 JacksonTypeHandler 写出），内置角色不变
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-data-scope", token, Body(custom, [null])))
            .GetBoolean());
        Assert.Equal("2|[null]", await ScopeAsync(custom));
        Assert.Equal("1|[7]", await ScopeAsync(builtIn));
    }

    /// <summary>自定义数据范围含 null（Java 拼部门条件时拆箱失败）：用户分页按系统异常；个人中心关闭了数据权限，照常返回。</summary>
    [Fact]
    public async Task NullDeptInDataScopeFailsScopedQueries()
    {
        var (userId, roleId, token) = await AdminSeed.GrantedUserAsync(fixture, 1, ["system:user:query"], dataScope: 2);
        await AdminSeed.ExecuteAsync(fixture, "UPDATE system_role SET data_scope_dept_ids = '[null]' WHERE id = @roleId", new { roleId });
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Get, "/system/user/page?pageNo=1&pageSize=10", token));
        Assert.Equal(userId, Http.AssertSuccess(await CallAsync(HttpMethod.Get, "/system/user/profile/get", token)).GetProperty("id").GetInt64());
    }

    [Fact]
    public async Task WritesWorkOnSingleConnectionPool()
    {
        var client = fixture.SingleConnectionClient;
        var (_, token, _, _) = await Http.LoginAsync(client);
        Task<JsonElement> CallAsync(HttpMethod method, string url, object? json = null) => Http.SendAsync(client, method, "/admin-api" + url, json, 1, token);
        var suffix = AdminSeed.Tag();

        // 角色创建：事务提交后写操作日志
        var roleId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/role/create", new { name = "单连接" + suffix, code = "single_" + suffix, sort = 1, status = 0 })).GetInt64();
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_operate_log WHERE type = 'SYSTEM 角色' AND biz_id = @roleId", new { roleId }));
        // 授权菜单：READ COMMITTED 事务里加共享锁
        var menuId = await AdminSeed.InsertAsync(fixture,
            "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status) VALUES (@name, @name, 3, 0, 0, '', '#', 0)", new { name = "it:single:" + suffix });
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/permission/assign-role-menu", new { roleId, menuIds = new[] { menuId } })).GetBoolean());

        // 创建租户：先失败回滚（不写操作日志），再成功（提交后在新租户写日志）
        var packageId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create",
            new { name = "单连接套餐" + suffix, status = 0, menuIds = new[] { menuId } })).GetInt64();
        object Tenant(int accountCount) => new
        {
            name = "it-single-" + suffix,
            contactName = "联系人",
            status = 0,
            websites = Array.Empty<string>(),
            packageId,
            expireTime = 4_070_908_800_000,
            accountCount,
            username = "itsg" + suffix,
            password = "pass1234",
        };
        var lastLog = await AdminSeed.ScalarAsync(fixture, "SELECT COALESCE(MAX(id), 0) FROM system_operate_log");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/system/tenant/create", Tenant(0)), 1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(0)！");
        Assert.Equal(0, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_operate_log WHERE id > @lastLog AND type IN ('SYSTEM 角色', 'SYSTEM 用户')", new { lastLog }));
        var tenantId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant/create", Tenant(5))).GetInt64();
        Assert.Equal(2, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_operate_log WHERE id > @lastLog AND tenant_id = @tenantId AND type IN ('SYSTEM 角色', 'SYSTEM 用户')", new { lastLog, tenantId }));

        // 套餐删除：READ COMMITTED 事务里加写锁、复查使用情况；批量里有在用的整批拒绝，未用的单独删除成功
        var sparePackage = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/tenant-package/create",
            new { name = "单连接空套餐" + suffix, status = 0, menuIds = Array.Empty<long>() })).GetInt64();
        Http.AssertError(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete-list?ids={sparePackage},{packageId}"),
            1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/tenant-package/delete?id={sparePackage}")).GetBoolean());
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture,
            "SELECT COUNT(*) FROM system_tenant_package WHERE id IN (@sparePackage, @packageId) AND deleted = b'1'", new { sparePackage, packageId }));

        // 用户创建（用户与岗位关系同一事务）、批量删除含 null 整体回滚
        var postId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/post/create", new { name = "单连接岗位" + suffix, code = "sp" + suffix, sort = 1, status = 0 })).GetInt64();
        var userId = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/system/user/create",
            new { username = "itsu" + suffix, nickname = "单连接", password = "pass1234", postIds = new[] { postId } })).GetInt64();
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_user_post WHERE user_id = @userId AND post_id = @postId", new { userId, postId }));
        AdminSeed.AssertSystemError(await CallAsync(HttpMethod.Delete, $"/system/user/delete-list?ids={userId},,"));
        Assert.Equal(1, await AdminSeed.ScalarAsync(fixture, "SELECT COUNT(*) FROM system_users WHERE id = @userId AND deleted = b'0'", new { userId }));
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/system/user/delete?id={userId}")).GetBoolean());
    }
}
