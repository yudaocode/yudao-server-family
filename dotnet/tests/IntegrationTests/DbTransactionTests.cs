using System.Globalization;
using System.Security.Cryptography;
using SqlSugar;
using Xunit;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Sms;

namespace Yudao.IntegrationTests;

/// <summary>
/// <see cref="DbFactory.InTransactionAsync{T}"/> 与 <see cref="DbNamedLock"/> 的清理在真库上的行为（MySQL 与 PostgreSQL 都跑）：回滚或释放失败时
/// 调用方收到 work 的原始异常；正常回滚与提交后连接回到池里继续使用，断开的连接不回池。用单连接池（最大 1 条）观察连接是否被复用。
/// </summary>
public sealed class DbTransactionTests(ServerFixture fixture)
{
    private DbFactory Db => fixture.Db;

    /// <summary>work 抛出、连接完好：回滚后原样抛出，写入不在库里；单连接池里提交、回滚、再提交用的是同一个数据库会话（连接正常归还）。</summary>
    [Fact]
    public async Task RollbackKeepsExceptionAndReturnsConnection()
    {
        var single = SingleConnectionFactory();
        var mobile = NewMobile();
        var first = await single.InTransactionAsync(SessionIdAsync);
        long failedSession = 0;
        var error = await Assert.ThrowsAsync<ArithmeticException>(() => single.InTransactionAsync<int>(async tx =>
        {
            failedSession = await SessionIdAsync(tx);
            await InsertCodeAsync(tx, mobile);
            throw new ArithmeticException("synthetic");
        }));
        Assert.Equal("synthetic", error.Message);
        Assert.Equal(first, failedSession);
        Assert.Equal(0, await CodeCountAsync(mobile));
        Assert.Equal(first, await single.InTransactionAsync(SessionIdAsync));
    }

    /// <summary>
    /// 事务里本会话被强制断开（库端确认会话已结束）后 work 抛出：回滚在断开的连接上失败，调用方仍收到 work 的原始异常，而不是回滚或释放连接时的驱动异常；
    /// 写入随会话回滚；断开的连接不回到池里，单连接池的下一个事务换新会话照常提交。
    /// </summary>
    [Fact]
    public async Task KilledSessionKeepsOriginalException()
    {
        var single = SingleConnectionFactory();
        var mobile = NewMobile();
        var killed = "";
        var error = await Assert.ThrowsAsync<ArithmeticException>(() => single.InTransactionAsync<int>(async tx =>
        {
            var session = await SessionIdAsync(tx);
            killed = await SessionMarkAsync(Db, session);
            await InsertCodeAsync(tx, mobile);
            await KillAndWaitGoneAsync(Db, session);
            throw new ArithmeticException("synthetic");
        }));
        Assert.Equal("synthetic", error.Message);
        Assert.Equal(0, await CodeCountAsync(mobile));
        var next = await single.InTransactionAsync(async tx => await SessionMarkAsync(Db, await SessionIdAsync(tx)));
        Assert.NotEqual(killed, next);
    }

    /// <summary>
    /// 持锁事务里持锁会话被强制断开后 work 抛出：调用方收到原始异常（MySQL 独占连接与 PostgreSQL 池内事务两条路径）；锁随会话结束由库端异步收回
    /// （生产语义：下一个签发要等库端清理完会话），之后同名照常取锁写入一条。
    /// </summary>
    [Fact]
    public async Task KilledLockHolderKeepsOriginalException()
    {
        var mobile = NewMobile();
        var name = "it_named_lock:" + mobile;
        var error = await Assert.ThrowsAsync<ArithmeticException>(() => DbNamedLock.InLockedTransactionAsync<int>(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            await InsertCodeAsync(db, mobile);
            var holder = await NamedLockProbe.HolderAsync(Db, name);
            Assert.NotNull(holder);
            await KillAndWaitGoneAsync(Db, holder.Value);
            throw new ArithmeticException("synthetic");
        }, () => new TimeoutException("busy")));
        Assert.Equal("synthetic", error.Message);
        Assert.Equal(0, await CodeCountAsync(mobile));
        await NamedLockProbe.WaitReleasedAsync(Db, name);
        await DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            await InsertCodeAsync(db, mobile);
            return 0;
        }, () => new TimeoutException("busy"));
        Assert.Equal(1, await CodeCountAsync(mobile));
    }

    /// <summary>与服务同一连接串、最大 1 条连接的工厂（连接池按连接串共享，集成测试串行运行）。</summary>
    private static DbFactory SingleConnectionFactory() =>
        DbFactory.FromUrl(Environment.GetEnvironmentVariable(ServerFixture.DatabaseUrlVariable)!, 1);

    /// <summary>当前数据库会话的编号：MySQL CONNECTION_ID()，PostgreSQL pg_backend_pid()。</summary>
    private Task<long> SessionIdAsync(ISqlSugarClient db) =>
        db.Ado.GetLongAsync(TestSql.For(Db.Dialect, "SELECT CONNECTION_ID()"));

    /// <summary>不会复用的会话标识：SQL Server 会立即把断开的会话号分给新连接，改用 connection_id；MySQL、PostgreSQL 就是会话编号。</summary>
    private static Task<string> SessionMarkAsync(DbFactory db, long session) => db.Dialect == DbDialect.SqlServer
        ? db.Create().Ado.GetStringAsync("SELECT CAST(connection_id AS varchar(36)) FROM sys.dm_exec_connections WHERE session_id = @session", new { session })
        : Task.FromResult(session.ToString(CultureInfo.InvariantCulture));

    /// <summary>
    /// 另开会话强制断开 session，等库端确认它已结束（PostgreSQL pg_stat_activity，MySQL information_schema.processlist，SQL Server
    /// sys.dm_exec_connections）。
    /// </summary>
    private static async Task KillAndWaitGoneAsync(DbFactory db, long session)
    {
        var mark = await SessionMarkAsync(db, session);
        await NamedLockProbe.KillAsync(db, session);
        var sql = db.Dialect switch
        {
            DbDialect.PostgreSql => "SELECT COUNT(*) FROM pg_stat_activity WHERE pid = @session",
            DbDialect.SqlServer => "SELECT COUNT(*) FROM sys.dm_exec_connections WHERE connection_id = CAST(@mark AS uniqueidentifier)",
            _ => "SELECT COUNT(*) FROM information_schema.processlist WHERE id = @session",
        };
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (await db.Create().Ado.GetIntAsync(sql, new { session, mark }) > 0)
        {
            Assert.True(DateTime.UtcNow < deadline, "被断开的会话没有在 10 秒内结束");
            await Task.Delay(50, Http.Ct);
        }
    }

    private static Task<long> InsertCodeAsync(ISqlSugarClient db, string mobile) =>
        db.InsertAsync(new SmsCodeDO
        {
            Mobile = mobile,
            Code = "123456",
            Scene = 21,
            TodayIndex = 1,
            CreateIp = "127.0.0.1",
            Used = 0,
            TenantId = 1,
        }, DateTime.Now, null);

    private Task<int> CodeCountAsync(string mobile) =>
        Db.Create().Ado.GetIntAsync("SELECT COUNT(*) FROM system_sms_code WHERE mobile = @mobile", new { mobile });

    private static string NewMobile() => "139" + RandomNumberGenerator.GetInt32(0, 100_000_000).ToString("D8", CultureInfo.InvariantCulture);
}
