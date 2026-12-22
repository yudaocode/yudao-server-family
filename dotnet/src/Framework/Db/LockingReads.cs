using System.Collections.Concurrent;
using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 加锁读（排他锁或共享锁）：由已经带好租户与删除条件的单表查询生成 SQL，在调用方事务句柄上执行。
/// 当前读能看到其它事务刚提交的行（PostgreSQL、SQL Server READ COMMITTED 下加锁读同样取最新提交的版本）。
/// SQL Server 没有 FOR UPDATE，在表名后加提示：共享读用 REPEATABLEREAD 把共享锁持有到事务结束，排他读用 XLOCK。Java 的
/// <c>ForUpdateInnerInterceptor</c> 用 UPDLOCK，它与共享锁相容，排他读不会等共享读的事务提交，删除套餐会漏看正在创建的租户。
/// <para>
/// Ado 原生查询按列名直接匹配属性名，不经过实体的 snake_case 映射，所以这里显式选出 <c>`db_col` AS `Prop`</c>（引号按方言），
/// 否则 access_token 之类的列会映射成 null。按方言分别缓存选择列表。
/// </para>
/// </summary>
public static class LockingReads
{
    private static readonly ConcurrentDictionary<(Type, DbDialect), string> SelectLists = new();

    public static Task<List<T>> ToListForUpdateAsync<T>(this ISugarQueryable<T> query, ISqlSugarClient tx) =>
        ExecuteAsync(query, tx, " FOR UPDATE", "WITH(XLOCK, ROWLOCK) ");

    public static Task<List<T>> ToListForShareAsync<T>(this ISugarQueryable<T> query, ISqlSugarClient tx) =>
        ExecuteAsync(query, tx, tx.IsPostgreSql() ? " FOR SHARE" : " LOCK IN SHARE MODE", "WITH(REPEATABLEREAD, ROWLOCK) ");

    private static Task<List<T>> ExecuteAsync<T>(ISugarQueryable<T> query, ISqlSugarClient tx, string lockClause, string tableHint)
    {
        var select = SelectLists.GetOrAdd((typeof(T), tx.Dialect()), _ => BuildSelectList<T>(tx));
        if (tx.Dialect() == DbDialect.SqlServer)
        {
            var hinted = query.With(tableHint).Select<T>(select).ToSql();
            return tx.Ado.SqlQueryAsync<T>(hinted.Key, hinted.Value);
        }
        var sql = query.Select<T>(select).ToSql();
        return tx.Ado.SqlQueryAsync<T>(sql.Key + lockClause, sql.Value);
    }

    private static string BuildSelectList<T>(ISqlSugarClient tx)
    {
        var columns = tx.EntityMaintenance.GetEntityInfo<T>().Columns
            .Where(column => !column.IsIgnore && !string.IsNullOrEmpty(column.DbColumnName))
            .Select(column => tx.QuoteName(column.DbColumnName) + " AS " + tx.QuoteName(column.PropertyName));
        return string.Join(",", columns);
    }
}
