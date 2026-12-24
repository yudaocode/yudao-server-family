using System.Data.Common;
using System.Globalization;
using System.Security.Cryptography;
using Xunit;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Sms;

namespace Yudao.IntegrationTests;

/// <summary>
/// <see cref="DbNamedLock"/> 在真库上的行为（MySQL 与 PostgreSQL 都跑，按 YUDAO_IT_DATABASE_URL 的方言）：持锁事务里写入的行在会话被强制断开时
/// 一起回滚、锁同时收回，重试照常写入一条；锁被占用时不执行 work；work 抛出时回滚并释放锁；驱动读出的取锁结果按三态解释。
/// </summary>
public sealed class DbNamedLockTests(ServerFixture fixture)
{
    private static CancellationToken Ct => Http.Ct;

    private DbFactory Db => fixture.Db;

    /// <summary>
    /// 写入后、提交前强制断开持锁会话（MySQL KILL 连接，PostgreSQL pg_terminate_backend）：提交失败，写入的行不在库里，锁已收回；同名重试写入一条。
    /// </summary>
    [Fact]
    public async Task KilledSessionRollsBackUncommittedWriteAndRetryWritesOnce()
    {
        var mobile = NewMobile();
        var name = "it_named_lock:" + mobile;
        var inserted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var resume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var running = Task.Run(() => DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            await InsertCodeAsync(db, mobile);
            inserted.SetResult();
#pragma warning disable VSTHRD003 // resume 由本测试在断开会话后完成，用来把提交推迟到断开之后
            await resume.Task;
#pragma warning restore VSTHRD003
            return 0;
        }, () => new InvalidOperationException("busy")), Ct);

        await inserted.Task.WaitAsync(TimeSpan.FromSeconds(30), Ct);
        var holder = await NamedLockProbe.HolderAsync(Db, name);
        Assert.NotNull(holder);
        // SQL Server 默认的读已提交要等写入方结束，这里跳过被锁住的行，只数已提交的
        Assert.Equal(0, await CodeCountAsync(mobile, Db.Dialect == DbDialect.SqlServer ? " WITH (READPAST)" : ""));
        await NamedLockProbe.KillAsync(Db, holder.Value);
        resume.SetResult();

#pragma warning disable VSTHRD003 // running 是本测试用 Task.Run 启动的持锁事务
        var error = await Assert.ThrowsAnyAsync<Exception>(() => running);
#pragma warning restore VSTHRD003
        Assert.NotEqual("busy", error.Message);
        Assert.Equal(0, await CodeCountAsync(mobile));
        await NamedLockProbe.WaitReleasedAsync(Db, name);

        await DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            await InsertCodeAsync(db, mobile);
            return 0;
        }, () => new InvalidOperationException("busy"));
        Assert.Equal(1, await CodeCountAsync(mobile));
        Assert.Null(await NamedLockProbe.HolderAsync(Db, name));
    }

    /// <summary>
    /// 持锁期间同名再取不执行 work、抛出 busy 生成的异常，不同名照常；work 抛出时回滚写入、原样抛出，返回后锁都已释放：MySQL 提交与回滚成功后都显式
    /// RELEASE_LOCK，PostgreSQL 事务结束即释放，所以返回后紧接着查持有者为空。会话被断开的情形锁由库端异步收回，那些用例用 WaitReleasedAsync 等待。
    /// </summary>
    [Fact]
    public async Task BusySkipsWorkAndFailureRollsBack()
    {
        var mobile = NewMobile();
        var name = "it_named_lock:" + mobile;
        var nestedRan = false;
        await DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            Assert.NotNull(await NamedLockProbe.HolderAsync(Db, name));
            var busy = await Assert.ThrowsAsync<TimeoutException>(() => DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, _ =>
            {
                nestedRan = true;
                return Task.FromResult(0);
            }, () => new TimeoutException("busy")));
            Assert.Equal("busy", busy.Message);
            Assert.Equal(1, await DbNamedLock.InLockedTransactionAsync(Db, name + ":other", SmsCodeService.SendLockRow, _ => Task.FromResult(1),
                () => new TimeoutException("busy")));
            return 0;
        }, () => new TimeoutException("busy"));
        Assert.False(nestedRan);
        Assert.Null(await NamedLockProbe.HolderAsync(Db, name));

        var failure = await Assert.ThrowsAsync<ArithmeticException>(() => DbNamedLock.InLockedTransactionAsync<int>(Db, name, SmsCodeService.SendLockRow, async db =>
        {
            await InsertCodeAsync(db, mobile);
            throw new ArithmeticException("synthetic");
        }, () => new TimeoutException("busy")));
        Assert.Equal("synthetic", failure.Message);
        Assert.Equal(0, await CodeCountAsync(mobile));
        Assert.Null(await NamedLockProbe.HolderAsync(Db, name));
    }

    /// <summary>几个会话同时首次申请同一名称：同一时刻只有一个在执行 work，其余等它结束或报锁忙，占位行不留在表里。每轮换新名称。</summary>
    [Fact]
    public async Task FirstConcurrentAcquireRunsOneAtATime()
    {
        for (var round = 0; round < 10; round++)
        {
            var name = "it_named_lock:" + NewMobile();
            var inside = 0;
            var overlapped = false;
            var ran = 0;
            await Task.WhenAll(Enumerable.Range(0, 8).Select(_ => Task.Run(async () =>
            {
                try
                {
                    await DbNamedLock.InLockedTransactionAsync(Db, name, SmsCodeService.SendLockRow, async _ =>
                    {
                        overlapped |= Interlocked.Increment(ref inside) > 1;
                        Interlocked.Increment(ref ran);
                        await Task.Delay(20, Ct);
                        return Interlocked.Decrement(ref inside);
                    }, () => new TimeoutException("busy"));
                }
                catch (TimeoutException exception) when (exception.Message == "busy")
                {
                }
            }, Ct)));
            Assert.False(overlapped, "同名锁的两个会话同时在执行");
            Assert.True(ran > 0);
        }
        Assert.Equal(0, await Db.Create().Ado.GetIntAsync("SELECT COUNT(*) FROM system_sms_code WHERE id < 0"));
    }

    /// <summary>
    /// 驱动实际读出的取锁结果：MySqlConnector 读 GET_LOCK 为 long 1 / 0、SQL NULL 为 DBNull，Npgsql 读 pg_try_advisory_xact_lock 为 bool；
    /// 分别解释为取到、锁忙、出错。MySQL 8.4.13 等锁时 KILL QUERY 报 1317 而不返回 NULL，真实的 GET_LOCK NULL 造不出来，这里用同列类型的 NULL。
    /// </summary>
    [Fact]
    public async Task DriverResultsMapToThreeStates()
    {
        var name = "it_named_lock:" + NewMobile();
        var owner = Db.CreateUnpooledConnection();
        var other = Db.CreateUnpooledConnection();
        await using (owner)
        await using (other)
        {
            await owner.OpenAsync(Ct);
            await other.OpenAsync(Ct);
            if (Db.Dialect == DbDialect.PostgreSql)
            {
                await NamedLockProbe.ExecuteAsync(owner, "BEGIN");
                await NamedLockProbe.ExecuteAsync(other, "BEGIN");
                var sql = "SELECT pg_try_advisory_xact_lock(" + DbNamedLock.PostgreSqlLockKey(owner) + ")";
                Assert.Equal(true, await NamedLockProbe.ScalarAsync(owner, sql, name));
                Assert.True(DbNamedLock.Interpret(await NamedLockProbe.ScalarAsync(owner, sql, name)));
                var busy = await NamedLockProbe.ScalarAsync(other, sql, name);
                Assert.Equal(false, busy);
                Assert.False(DbNamedLock.Interpret(busy));
                var nul = await NamedLockProbe.ScalarAsync(other, "SELECT CAST(NULL AS boolean)", name);
                Assert.IsType<DBNull>(nul);
                Assert.Null(DbNamedLock.Interpret(nul));
                await NamedLockProbe.ExecuteAsync(owner, "ROLLBACK");
                await NamedLockProbe.ExecuteAsync(other, "ROLLBACK");
            }
            else if (Db.Dialect == DbDialect.SqlServer)
            {
                static Exception Busy() => new TimeoutException("busy");
                await NamedLockProbe.ExecuteAsync(owner, "BEGIN TRANSACTION");
                await NamedLockProbe.ExecuteAsync(other, "BEGIN TRANSACTION");
                var acquired = await NamedLockProbe.ScalarAsync(owner, DbNamedLock.SqlServerLockSql, name);
                Assert.Equal(0, acquired);
                DbNamedLock.EnsureSqlServerAcquired(acquired, Busy);
                var busy = await NamedLockProbe.ScalarAsync(other, DbNamedLock.SqlServerLockSql, name);
                Assert.Equal(-1, busy);
                Assert.Throws<TimeoutException>(() => DbNamedLock.EnsureSqlServerAcquired(busy, Busy));
                // -999 是 sp_getapplock 对参数错误的返回值，按系统错误抛出而不是锁忙
                var error = await NamedLockProbe.ScalarAsync(other, "SELECT -999", name);
                Assert.Throws<InvalidOperationException>(() => DbNamedLock.EnsureSqlServerAcquired(error, Busy));
                await NamedLockProbe.ExecuteAsync(owner, "ROLLBACK");
                await NamedLockProbe.ExecuteAsync(other, "ROLLBACK");
            }
            else
            {
                const string sql = "SELECT GET_LOCK(" + DbNamedLock.MySqlLockNameSql + ", 0)";
                var acquired = await NamedLockProbe.ScalarAsync(owner, sql, name);
                Assert.Equal(1L, acquired);
                Assert.True(DbNamedLock.Interpret(acquired));
                var busy = await NamedLockProbe.ScalarAsync(other, sql, name);
                Assert.Equal(0L, busy);
                Assert.False(DbNamedLock.Interpret(busy));
                // 与 GET_LOCK 同为 BIGINT 的 SQL NULL
                var nul = await NamedLockProbe.ScalarAsync(other, "SELECT IF(@name IS NULL, GET_LOCK('it_never', 0), NULL)", name);
                Assert.IsType<DBNull>(nul);
                Assert.Null(DbNamedLock.Interpret(nul));
            }
        }
        await NamedLockProbe.WaitReleasedAsync(Db, name);
    }

    private static Task<long> InsertCodeAsync(SqlSugar.ISqlSugarClient db, string mobile) =>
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

    private Task<int> CodeCountAsync(string mobile, string tableHint = "") =>
        Db.Create().Ado.GetIntAsync("SELECT COUNT(*) FROM system_sms_code" + tableHint + " WHERE mobile = @mobile", new { mobile });

    private static string NewMobile() => "138" + RandomNumberGenerator.GetInt32(0, 100_000_000).ToString("D8", CultureInfo.InvariantCulture);
}

/// <summary>集成测试用的命名锁探测：查持有者、强制断开持有者会话、挡住整张表。</summary>
internal static class NamedLockProbe
{
    /// <summary>
    /// 持有命名锁 name 的会话：MySQL 连接号（IS_USED_LOCK，锁名同 <see cref="DbNamedLock"/> 带库名），PostgreSQL 后端 pid（本库的 advisory 锁），
    /// SQL Server 会话号（本库的 APPLICATION 锁，库端只显示锁名的前 32 个字符）。
    /// </summary>
    public static async Task<long?> HolderAsync(DbFactory db, string name)
    {
        await using var connection = db.CreateConnection();
        await connection.OpenAsync(Http.Ct);
        var sql = db.Dialect switch
        {
            DbDialect.PostgreSql => "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1"
                + " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                + " AND ((classid::bigint << 32) | objid::bigint) = " + DbNamedLock.PostgreSqlLockKey(connection) + " LIMIT 1",
            DbDialect.SqlServer => "SELECT TOP (1) request_session_id FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION'"
                + " AND request_status LIKE 'GRANT%' AND resource_database_id = DB_ID()"
                + " AND CHARINDEX('[' + LEFT(@name, 32) + ']', resource_description) > 0",
            _ => "SELECT IS_USED_LOCK(" + DbNamedLock.MySqlLockNameSql + ")",
        };
        var holder = await ScalarAsync(connection, sql, name);
        return holder is null or DBNull ? null : Convert.ToInt64(holder, CultureInfo.InvariantCulture);
    }

    /// <summary>强制断开会话：MySQL、SQL Server <c>KILL</c> 连接，PostgreSQL <c>pg_terminate_backend</c>。</summary>
    public static async Task KillAsync(DbFactory db, long holder)
    {
        if (db.Dialect == DbDialect.PostgreSql)
        {
            Assert.Equal(true, await db.Create().Ado.GetScalarAsync("SELECT pg_terminate_backend(@pid)", new { pid = holder > int.MaxValue ? (object)holder : (int)holder }));
        }
        else
        {
            await db.Create().Ado.ExecuteCommandAsync("KILL " + holder.ToString(CultureInfo.InvariantCulture));
        }
    }

    /// <summary>等被断开的会话在库端结束、锁收回（库端清理会话是异步的）。</summary>
    public static async Task WaitReleasedAsync(DbFactory db, string name)
    {
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (await HolderAsync(db, name) is not null)
        {
            Assert.True(DateTime.UtcNow < deadline, "命名锁没有在 10 秒内收回");
            await Task.Delay(50, Http.Ct);
        }
    }

    /// <summary>
    /// 另开一个会话挡住整张表的读写（MySQL <c>LOCK TABLES … WRITE</c>，PostgreSQL 事务内 <c>ACCESS EXCLUSIVE</c>，SQL Server 事务内 <c>TABLOCKX</c>），
    /// 用 <see cref="UnblockAsync"/> 放开。
    /// </summary>
    public static async Task<DbConnection> BlockTableAsync(DbFactory db, string table)
    {
        var connection = db.CreateConnection();
        try
        {
            await connection.OpenAsync(Http.Ct);
            if (db.Dialect == DbDialect.PostgreSql)
            {
                await ExecuteAsync(connection, "BEGIN");
                await ExecuteAsync(connection, "LOCK TABLE " + table + " IN ACCESS EXCLUSIVE MODE");
            }
            else if (db.Dialect == DbDialect.SqlServer)
            {
                await ExecuteAsync(connection, "BEGIN TRANSACTION");
                await ExecuteAsync(connection, "SELECT COUNT(*) FROM " + table + " WITH (TABLOCKX, HOLDLOCK)");
            }
            else
            {
                await ExecuteAsync(connection, "LOCK TABLES " + table + " WRITE");
            }
            return connection;
        }
        catch
        {
            await connection.DisposeAsync();
            throw;
        }
    }

    public static async Task UnblockAsync(DbFactory db, DbConnection connection)
    {
        await using (connection)
        {
            await ExecuteAsync(connection, db.Dialect == DbDialect.MySql ? "UNLOCK TABLES" : "ROLLBACK");
        }
    }

    /// <summary>在指定连接上执行带一个参数 @name 的查询，返回驱动读出的原始值。</summary>
    public static async Task<object?> ScalarAsync(DbConnection connection, string sql, string name)
    {
        var command = connection.CreateCommand();
        await using (command)
        {
            command.CommandText = sql;
            var parameter = command.CreateParameter();
            parameter.ParameterName = "@name";
            parameter.Value = name;
            command.Parameters.Add(parameter);
            return await command.ExecuteScalarAsync(Http.Ct);
        }
    }

    public static async Task ExecuteAsync(DbConnection connection, string sql)
    {
        var command = connection.CreateCommand();
        await using (command)
        {
            command.CommandText = sql;
            await command.ExecuteNonQueryAsync(Http.Ct);
        }
    }
}
