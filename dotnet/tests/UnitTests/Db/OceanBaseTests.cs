using System.Data;
using Xunit;
using Yudao.Framework.Db;

namespace Yudao.UnitTests.Db;

/// <summary>OceanBase 与 MySQL 协议相同而行为不同的两处：默认隔离级别、首次并发 GET_LOCK 不互斥。只核对下发的语句，不代表真库结果。</summary>
public class OceanBaseTests
{
    private const string OceanBase = "5.7.25-OceanBase_CE-v4.4.2.1";

    private static readonly DbLockRow Row = new("t", "a", "b");

    /// <summary>不指定隔离级别时驱动固定下发 REPEATABLE READ；OceanBase 默认是 READ COMMITTED，版本只查一次。显式指定的级别不变。</summary>
    [Theory]
    [InlineData(OceanBase, IsolationLevel.Unspecified, "read committed")]
    [InlineData(OceanBase, IsolationLevel.Serializable, "serializable")]
    [InlineData("8.4.13", IsolationLevel.Unspecified, "repeatable read")]
    public async Task DefaultIsolationLevel(string version, IsolationLevel level, string expected)
    {
        await using var server = new FakeMySqlServer(version);
        var factory = DbFactory.FromUrl(server.Url, 2);
        for (var i = 0; i < 2; i++)
        {
            Assert.Equal(1, await factory.InTransactionAsync(_ => Task.FromResult(1), level));
        }
        var levels = server.Statements.Where(sql => sql.Contains("isolation level", StringComparison.OrdinalIgnoreCase)).ToList();
        Assert.Equal(2, levels.Count);
        Assert.All(levels, sql => Assert.Contains("isolation level " + expected, sql, StringComparison.OrdinalIgnoreCase));
        Assert.Equal(level == IsolationLevel.Unspecified ? 1 : 0, server.Statements.Count(sql => sql == "SELECT VERSION()"));
    }

    /// <summary>几个会话的 GET_LOCK 都返回 1 时，由占位行保证同一时刻只有一个在执行；其它 MySQL 不写占位行。</summary>
    [Fact]
    public async Task NamedLockTakesRowLock()
    {
        await using var server = new FakeMySqlServer(OceanBase);
        var factory = DbFactory.FromUrl(server.Url, 8);
        var inside = 0;
        var most = 0;
        var results = await Task.WhenAll(Enumerable.Range(0, 4).Select(_ => DbNamedLock.InLockedTransactionAsync(factory, "first", Row, async _ =>
        {
            most = Math.Max(most, Interlocked.Increment(ref inside));
            await Task.Delay(50, TestContext.Current.CancellationToken);
            Interlocked.Decrement(ref inside);
            return 1;
        }, Busy)));
        Assert.Equal((4, 1), (results.Sum(), most));
        var id = DbNamedLock.LockRowId("first");
        Assert.True(id < 0);
        Assert.Equal(4, server.Statements.Count(sql => sql == $"INSERT INTO t (id, a, b) VALUES ({id}, '0', '0')"));
        Assert.Equal(4, server.Statements.Count(sql => sql == $"DELETE FROM t WHERE id = {id}"));

        await using var mysql = new FakeMySqlServer("8.4.13");
        await DbNamedLock.InLockedTransactionAsync(DbFactory.FromUrl(mysql.Url, 2), "first", Row, _ => Task.FromResult(1), Busy);
        Assert.DoesNotContain(mysql.Statements, sql => sql.StartsWith("INSERT", StringComparison.Ordinal));
    }

    /// <summary>占位行等锁超时（1205）按锁忙，其它错误原样抛出；两种都不执行 work，并回滚、释放。</summary>
    [Theory]
    [InlineData(1205, typeof(TimeoutException))]
    [InlineData(1062, typeof(MySqlConnector.MySqlException))]
    public async Task RowLockFailure(int error, Type expected)
    {
        await using var server = new FakeMySqlServer(OceanBase) { InsertError = (ushort)error };
        var ran = false;
        var exception = await Record.ExceptionAsync(() => DbNamedLock.InLockedTransactionAsync(DbFactory.FromUrl(server.Url, 2), "first", Row, _ =>
        {
            ran = true;
            return Task.FromResult(1);
        }, Busy));
        Assert.IsType(expected, exception);
        Assert.False(ran);
        Assert.Contains(server.Statements, sql => sql.StartsWith("ROLLBACK", StringComparison.OrdinalIgnoreCase));
        Assert.Contains(server.Statements, sql => sql.Contains("RELEASE_LOCK", StringComparison.Ordinal));
    }

    private static TimeoutException Busy() => new("busy");
}
