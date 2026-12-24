using System.Buffers.Binary;
using System.Data;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using MySqlConnector;
using Npgsql;
using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 数据库命名锁：持锁期间在同一数据库会话的事务（读已提交）里执行一段「读—判断—写入」，取不到锁立即返回、不等待。锁跟随会话而不是租约，
/// 慢查询、库端排队都不会让持有者在提交之前失去它；锁在事务结束之后才释放，下一个持有者一定读得到本次提交的行。连接中途断开时会话随之结束：
/// 未提交的写入由数据库回滚，锁同时收回，本次调用以连接错误失败，不会在没有锁的新连接上继续写。
/// <list type="bullet">
/// <item>MySQL：<c>GET_LOCK(SHA1(CONCAT(DATABASE(), ':', 名称)), 0)</c>，锁属于整个服务器，锁名带上当前库名，同一服务器上的其它应用库互不影响
/// （40 个字符，不超过 64 的上限）。取锁、事务和业务语句都在一条不进连接池的独占连接上（<see cref="DbFactory.CreateUnpooled"/>），
/// 提交或回滚后关闭连接、结束会话，锁随之释放；MySqlConnector 归还池中连接时不重置会话，这条连接不能进池。</item>
/// <item>OceanBase：同一名称首次被并发申请时，GET_LOCK 可能对几个会话都返回 1，取到后还要在事务里占用 <see cref="DbLockRow"/> 的占位行
/// （<see cref="LockRowAsync"/>）。</item>
/// <item>PostgreSQL：事务内 <c>pg_try_advisory_xact_lock(hashtextextended(名称, 0))</c>，锁本来按库隔离，事务结束（提交、回滚或会话断开）
/// 自动释放，用连接池里的连接（<see cref="DbFactory.InTransactionAsync{T}"/>）。</item>
/// <item>SQL Server：事务内 <c>sp_getapplock</c>（所有者为事务、不等待），同样按库隔离、随事务结束释放。</item>
/// </list>
/// 取锁结果分三种（<see cref="Interpret"/>）：取到（1 / true）、被其它会话持有（0 / false，调用 busy 生成异常抛出）、数据库报告出错（GET_LOCK 返回
/// NULL，如内存不足或线程被 KILL）按系统错误抛出，不当作锁忙。
/// </summary>
public static class DbNamedLock
{
    private const string MySqlLockSql = "SELECT GET_LOCK(" + MySqlLockNameSql + ", 0)";

    private const string MySqlReleaseSql = "SELECT RELEASE_LOCK(" + MySqlLockNameSql + ")";

    internal const string SqlServerLockSql = "DECLARE @result int; EXEC @result = sp_getapplock @Resource = @name, @LockMode = 'Exclusive', "
        + "@LockOwner = 'Transaction', @LockTimeout = 0; SELECT @result";

    /// <summary>MySQL 实际锁名的表达式（参数 @name）：<c>SHA1(库名:名称)</c>，同一服务器上的其它应用库用同一名称也不冲突。</summary>
    internal const string MySqlLockNameSql = "SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', @name))";

    /// <summary>openGauss 5 报告 PostgreSQL 9.2，缺少 hashtextextended，改取锁名 MD5 的前 64 位。</summary>
    internal static string PostgreSqlLockKey(IDbConnection connection) =>
        ((NpgsqlConnection)connection).PostgreSqlVersion.Major < 11
            ? "('x' || substr(md5(CAST(@name AS text)), 1, 16))::bit(64)::bigint"
            : "hashtextextended(@name, 0)";

    /// <summary>
    /// 持有命名锁 name 时在一个读已提交事务里执行 work：work 只应使用传入的句柄。返回即已提交；work 抛出时回滚后原样抛出；锁被占用时不执行 work，
    /// 抛出 busy 生成的异常。row 是 OceanBase 上占位行所在的表，其它数据库不用。
    /// </summary>
    public static async Task<T> InLockedTransactionAsync<T>(DbFactory factory, string name, DbLockRow row, Func<ISqlSugarClient, Task<T>> work,
        Func<Exception> busy)
    {
        if (factory.Dialect is DbDialect.PostgreSql or DbDialect.SqlServer)
        {
            return await factory.InTransactionAsync(async tx =>
            {
                if (factory.Dialect == DbDialect.SqlServer)
                {
                    EnsureSqlServerAcquired(await tx.Ado.GetScalarAsync(SqlServerLockSql, new { name }).ConfigureAwait(false), busy);
                }
                else
                {
                    var sql = "SELECT pg_try_advisory_xact_lock(" + PostgreSqlLockKey(tx.Ado.Connection) + ")";
                    EnsureAcquired(await tx.Ado.GetScalarAsync(sql, new { name }).ConfigureAwait(false), busy);
                }
                return await work(tx).ConfigureAwait(false);
            }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        }

        var oceanBase = await factory.IsOceanBaseAsync().ConfigureAwait(false);
        var db = factory.CreateUnpooled();
        try
        {
            EnsureAcquired(await db.Ado.GetScalarAsync(MySqlLockSql, new { name }).ConfigureAwait(false), busy);
            await db.Ado.BeginTranAsync(IsolationLevel.ReadCommitted).ConfigureAwait(false);
            T result;
            try
            {
                if (oceanBase)
                {
                    await LockRowAsync(db, name, row, busy).ConfigureAwait(false);
                }
                result = await work(db).ConfigureAwait(false);
            }
            catch
            {
                // 回滚成功时同样显式释放：返回时同名锁已可再取，不依赖服务器异步处理断开。回滚失败时连接多半已断开，锁随会话结束由服务器收回
                if (await DbFactory.RollbackQuietlyAsync(db).ConfigureAwait(false))
                {
                    await ReleaseQuietlyAsync(db, name).ConfigureAwait(false);
                }
                throw;
            }
            await db.Ado.CommitTranAsync().ConfigureAwait(false);
            await ReleaseQuietlyAsync(db, name).ConfigureAwait(false);
            return result;
        }
        finally
        {
            // 关闭独占连接、结束会话：GET_LOCK 随之释放，未提交的事务（提交失败、回滚失败时）由数据库回滚。提交或回滚失败时 SqlSugar 仍挂着事务对象，
            // 先摘掉，免得 Dispose 在已断开的连接上再回滚一次、抛出的异常盖住原始错误
            db.Ado.Transaction = null;
            await db.Ado.CloseAsync().ConfigureAwait(false);
            db.Dispose();
        }
    }

    /// <summary>
    /// 在当前事务里占用由 name 算出的负数主键：插入后马上删除，行锁保留到事务结束，不留行。同名的另一个事务在插入时等待，前一个结束后才继续，
    /// 之后的查询（读已提交）读得到它提交的行；等锁超时（1205）按锁忙。不同名称算出同一主键时只会多等。只用于 OceanBase：InnoDB 上几个事务
    /// 这样争同一主键可能死锁。
    /// </summary>
    private static async Task LockRowAsync(ISqlSugarClient db, string name, DbLockRow row, Func<Exception> busy)
    {
        var id = LockRowId(name);
        try
        {
            await db.Ado.ExecuteCommandAsync(row.InsertSql, new { id }).ConfigureAwait(false);
        }
        catch (MySqlException exception) when (exception.ErrorCode == MySqlErrorCode.LockWaitTimeout)
        {
            throw busy();
        }
        await db.Ado.ExecuteCommandAsync(row.DeleteSql, new { id }).ConfigureAwait(false);
    }

    /// <summary>占位行的主键：名称 SHA-1 的前 52 位取负再减 1，总是负数。</summary>
    internal static long LockRowId(string name)
    {
#pragma warning disable CA5350 // 只用来把名称散列成主键，不涉及安全
        var hash = SHA1.HashData(Encoding.UTF8.GetBytes(name));
#pragma warning restore CA5350
        return -(long)(BinaryPrimitives.ReadUInt64BigEndian(hash) >> 12) - 1;
    }

    /// <summary>
    /// 提交或回滚成功后显式释放 GET_LOCK：关闭连接同样会释放，但服务器处理断开是异步的，显式释放后返回时同名锁已可再取。释放失败不抛出
    /// （提交后写入已生效；回滚后要抛出的是 work 的原始异常），随后关闭连接、结束会话时锁照样收回。
    /// </summary>
    private static async Task ReleaseQuietlyAsync(ISqlSugarClient db, string name)
    {
        try
        {
            await db.Ado.GetScalarAsync(MySqlReleaseSql, new { name }).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 写入已提交，释放失败只影响锁晚一点收回（关闭连接时），不能让调用方当作签发失败
        catch (Exception)
#pragma warning restore CA1031
        {
        }
    }

    /// <summary>
    /// 取锁语句的结果：true 取到、false 被其它会话持有、null 数据库报告出错。MySqlConnector 把 GET_LOCK 读成 long（1 / 0 / DBNull），Npgsql 把
    /// pg_try_advisory_xact_lock 读成 bool；其它整数类型与 0、1 以外的值同样按 1 / 0 / 出错判断。
    /// </summary>
    internal static bool? Interpret(object? result) => result switch
    {
        bool flag => flag,
        null or DBNull => null,
        sbyte or byte or short or ushort or int or uint or long or ulong or decimal =>
            Convert.ToDecimal(result, CultureInfo.InvariantCulture) switch
            {
                1m => true,
                0m => false,
                _ => null,
            },
        _ => null,
    };

    /// <summary>取到时返回；锁忙时抛出 busy 生成的异常；数据库报告出错时抛出 <see cref="InvalidOperationException"/>（按系统错误处理）。</summary>
    internal static void EnsureAcquired(object? result, Func<Exception> busy)
    {
        switch (Interpret(result))
        {
            case true:
                return;
            case false:
                throw busy();
            default:
                throw new InvalidOperationException("数据库命名锁取锁失败：数据库返回 " + Describe(result));
        }
    }

    /// <summary>sp_getapplock 的返回值：不小于 0 取到，-1 在等待时限（0）内没取到即锁忙，其余负数是取消、死锁或参数错误，按系统错误抛出。</summary>
    internal static void EnsureSqlServerAcquired(object? result, Func<Exception> busy)
    {
        switch (result)
        {
            case int and >= 0:
                return;
            case -1:
                throw busy();
            default:
                throw new InvalidOperationException("数据库命名锁取锁失败：sp_getapplock 返回 " + Describe(result));
        }
    }

    private static string Describe(object? result) => result is null or DBNull
        ? "NULL"
        : result.GetType().Name + " " + Convert.ToString(result, CultureInfo.InvariantCulture);
}
