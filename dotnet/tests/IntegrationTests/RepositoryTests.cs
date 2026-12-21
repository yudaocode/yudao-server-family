using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Dict;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.User;

namespace Yudao.IntegrationTests;

/// <summary>
/// 直接对真库验证 SqlSugar 映射、租户条件、逻辑删除与加锁读。
/// </summary>
public sealed class RepositoryTests(ServerFixture fixture)
{
    private static CancellationToken Ct => Http.Ct;

    [Fact]
    public async Task AppDictDataIsFilteredAndOrdered()
    {
        var service = fixture.Services.GetRequiredService<IDictDataService>();
        var rows = await service.GetDictDataListByTypeAsync("common_status");
        Assert.Equal(
        [
            new AppDictDataRespVO(16, "开启", "0", "common_status"),
            new AppDictDataRespVO(17, "关闭", "1", "common_status"),
        ], rows);
        Assert.Empty(await service.GetDictDataListByTypeAsync(" "));
    }

    [Fact]
    public async Task UsernameLookupIsScopedByTenant()
    {
        var users = fixture.Services.GetRequiredService<AdminUserService>();

        // 种子数据里 test 同时存在于租户 1（104）和租户 121（111），租户 122 没有
        var inTenant1 = await users.GetUserByUsernameAsync(TenantScope.Of(1), "test");
        var inTenant121 = await users.GetUserByUsernameAsync(TenantScope.Of(121), "test");
        var inTenant122 = await users.GetUserByUsernameAsync(TenantScope.Of(122), "test");

        Assert.Equal(104L, inTenant1?.Id);
        Assert.Equal(1L, inTenant1?.TenantId);
        Assert.Equal(111L, inTenant121?.Id);
        Assert.Equal(121L, inTenant121?.TenantId);
        Assert.Null(inTenant122);
    }

    [Fact]
    public async Task BitColumnsAndNullableAuditFieldsMap()
    {
        var db = fixture.Db.Create();
        var admin = await db.TenantQueryable<AdminUserDO>(TenantScope.Of(1)).Where(it => it.Id == 1).FirstAsync(Ct);

        Assert.NotNull(admin);
        Assert.False(admin.Deleted);
        Assert.Equal("admin", admin.Username);
        Assert.Equal(103L, admin.DeptId);
        Assert.Equal(0, admin.Status);
        Assert.StartsWith("$2a$04$", admin.Password, StringComparison.Ordinal);

        // 逻辑删除的行不会被入口查询带出：b'1' 必须映射为 true
        var deletedCount = await db.Ado.GetIntAsync(fixture.Sql("SELECT COUNT(*) FROM system_users WHERE deleted = b'1'"));
        var visibleCount = await db.QueryableNoTenant<AdminUserDO>().CountAsync(Ct);
        var totalCount = await db.Ado.GetIntAsync("SELECT COUNT(*) FROM system_users");
        Assert.Equal(totalCount - deletedCount, visibleCount);
    }

    [Fact]
    public async Task LockingReadsUseEntityColumnMapping()
    {
        var (_, accessToken, refreshToken, _) = await Http.LoginAsync(fixture.Client);
        var repository = fixture.Services.GetRequiredService<OAuth2TokenRepository>();

        var rows = await fixture.Db.InTransactionAsync(tx =>
            repository.SelectAccessTokensByRefreshTokenForUpdateAsync(tx, TenantScope.Of(1), refreshToken));
        var refresh = await fixture.Db.InTransactionAsync(tx =>
            repository.SelectRefreshTokenForUpdateAsync(tx, TenantScope.Of(1), refreshToken));

        var row = Assert.Single(rows);
        Assert.Equal(accessToken, row.AccessToken);
        Assert.Equal(refreshToken, row.RefreshToken);
        Assert.Equal(1L, row.UserId);
        Assert.Equal(2, row.UserType);
        Assert.Equal("default", row.ClientId);
        Assert.Equal(1L, row.TenantId);
        Assert.False(row.Deleted);
        Assert.NotEqual(default, row.ExpiresTime);
        Assert.NotNull(refresh);
        Assert.Equal(refreshToken, refresh.RefreshToken);

        // 其它租户作用域查不到
        var otherTenant = await fixture.Db.InTransactionAsync(tx =>
            repository.SelectAccessTokensByRefreshTokenForUpdateAsync(tx, TenantScope.Of(121), refreshToken));
        Assert.Empty(otherTenant);
    }

    [Fact]
    public async Task DateTimeColumnsUseConfiguredTimeZone()
    {
        var (_, accessToken, _, expiresTime) = await Http.LoginAsync(fixture.Client);
        var db = fixture.Db.Create();

        var stored = await db.Ado.SqlQuerySingleAsync<DateTime>(
            "SELECT expires_time FROM system_oauth2_access_token WHERE access_token = @token", new { token = accessToken });
        var createTime = await db.Ado.SqlQuerySingleAsync<DateTime>(
            "SELECT create_time FROM system_oauth2_access_token WHERE access_token = @token", new { token = accessToken });

        // 数据库存的是 Asia/Shanghai 的本地时间，接口返回的是同一时刻的毫秒时间戳。datetime(0) 按 MySQL 默认对小数秒四舍五入
        // （不是截断；Java 经 Connector/J 写入同样如此），所以两者相差不超过半秒
        var gap = Math.Abs(fixture.Clock.ToEpochMilli(stored) - expiresTime);
        Assert.True(gap <= 500, $"expires_time 与接口返回相差 {gap} ms");
        var drift = Math.Abs(fixture.Clock.ToEpochMilli(createTime) - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
        Assert.True(drift < 120_000, $"create_time 与当前时间相差 {drift} ms，时区换算不正确");
    }

    [Fact]
    public async Task UpdateWritesExplicitColumnsOnly()
    {
        var users = fixture.Services.GetRequiredService<AdminUserService>();
        var db = fixture.Db.Create();
        var before = await db.TenantQueryable<AdminUserDO>(TenantScope.Of(1)).Where(it => it.Id == 100).FirstAsync(Ct);

        await users.UpdateUserLoginAsync(TenantScope.Of(1), 100, "", null);
        var after = await db.TenantQueryable<AdminUserDO>(TenantScope.Of(1)).Where(it => it.Id == 100).FirstAsync(Ct);

        // 空字符串照常写入；匿名操作不改 updater；其余列不动
        Assert.Equal("", after.LoginIp);
        Assert.Equal(before.Updater, after.Updater);
        Assert.Equal(before.Nickname, after.Nickname);
        Assert.Equal(before.Password, after.Password);
        Assert.Equal(before.CreateTime, after.CreateTime);

        // 其它租户作用域的更新不影响该行
        await users.UpdateUserLoginAsync(TenantScope.Of(121), 100, "10.0.0.1", 1);
        var untouched = await db.TenantQueryable<AdminUserDO>(TenantScope.Of(1)).Where(it => it.Id == 100).FirstAsync(Ct);
        Assert.Equal("", untouched.LoginIp);
    }
}
