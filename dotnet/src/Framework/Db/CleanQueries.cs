using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 清理任务的物理删除，对应 Java 各清理方法（cleanJobLog、cleanAccessLog、cleanErrorLog、cleanAccessToken、cleanRefreshToken）的循环与
/// <c>SqlDialectUtils#deleteBatchByLessThan</c>：每批 limit 行，一批不足 limit 时结束，最多 <see cref="short.MaxValue"/> 批。
/// 清理任务标注 <c>@TenantIgnore</c>，物理删除、不看 deleted 与租户。
/// </summary>
public static class CleanQueries
{
    /// <summary>
    /// 删除 <paramref name="column"/> 早于 <paramref name="before"/> 的行，返回删除的总行数。截止值在开始时算一次，各批相同。
    /// <paramref name="table"/>、<paramref name="column"/> 只能是代码里的常量（拼进 SQL）。
    /// </summary>
    /// <param name="before">截止值：服务时区的墙上时间（Java <c>LocalDateTime.now().minusDays(n)</c>）。</param>
    public static async Task<int> CleanBeforeAsync(ISqlSugarClient db, string table, string column, DateTime before, int deleteLimit,
        CancellationToken cancellationToken)
    {
        var count = 0;
        for (var i = 0; i < short.MaxValue; i++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var deleted = await DeleteBatchAsync(db, table, column, before, deleteLimit).ConfigureAwait(false);
            count += deleted;
            if (deleted < deleteLimit)
            {
                break;
            }
        }
        return count;
    }

    /// <summary>
    /// <c>DELETE FROM 表 WHERE 列 &lt; ? LIMIT ?</c>（MySQL）；PostgreSQL 没有 DELETE ... LIMIT，用
    /// <c>DELETE FROM 表 WHERE id IN (SELECT id FROM 表 WHERE 列 &lt; ? LIMIT ?)</c>；SQL Server 用 <c>DELETE TOP (?)</c>。
    /// </summary>
    internal static string DeleteBatchSql(DbDialect dialect, string table, string column) => dialect switch
    {
        DbDialect.PostgreSql => $"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE {column} < @before LIMIT @limit)",
        DbDialect.SqlServer => $"DELETE TOP (@limit) FROM {table} WHERE {column} < @before",
        _ => $"DELETE FROM {table} WHERE {column} < @before LIMIT @limit",
    };

    private static Task<int> DeleteBatchAsync(ISqlSugarClient db, string table, string column, DateTime before, int limit) =>
        db.Ado.ExecuteCommandAsync(DeleteBatchSql(db.Dialect(), table, column),
            new SugarParameter("@before", before), new SugarParameter("@limit", limit));
}
