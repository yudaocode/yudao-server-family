using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 手写 SQL 片段的方言差异（MySQL、PostgreSQL），按句柄的连接类型选择；片段照 yudao <c>DbTypeEnum</c>、<c>SqlDialectUtils</c>。
/// </summary>
public static class SqlDialects
{
    public static bool IsPostgreSql(this ISqlSugarClient db) => db.CurrentConnectionConfig.DbType == SqlSugar.DbType.PostgreSQL;

    /// <summary>标识符加引号：MySQL 反引号，PostgreSQL 双引号（保留大小写）。</summary>
    public static string QuoteName(this ISqlSugarClient db, string name) => db.IsPostgreSql()
        ? "\"" + name.Replace("\"", "\"\"", StringComparison.Ordinal) + "\""
        : "`" + name.Replace("`", "``", StringComparison.Ordinal) + "`";

    /// <summary>
    /// <c>MyBatisUtils#findInSet</c>：参数值是否是逗号分隔列的一个元素。模板取自 <c>DbTypeEnum</c> 的 MY_SQL 与 POSTGRE_SQL；
    /// <paramref name="parameter"/> 是带 @ 的参数名，<paramref name="column"/> 是列名。
    /// </summary>
    public static string FindInSet(this ISqlSugarClient db, string parameter, string column) => db.IsPostgreSql()
        ? $"POSITION(',' || CAST({parameter} AS VARCHAR) || ',' IN ',' || {column} || ',') > 0"
        : $"FIND_IN_SET({parameter}, {column}) <> 0";
}
