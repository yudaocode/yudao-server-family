using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 手写 SQL 片段的方言差异（MySQL、PostgreSQL、SQL Server），按句柄的连接类型选择；片段照 yudao <c>DbTypeEnum</c>、<c>SqlDialectUtils</c>。
/// </summary>
public static class SqlDialects
{
    /// <summary>句柄所连数据库的方言。</summary>
    public static DbDialect Dialect(this ISqlSugarClient db) => db.CurrentConnectionConfig.DbType switch
    {
        SqlSugar.DbType.PostgreSQL => DbDialect.PostgreSql,
        SqlSugar.DbType.SqlServer => DbDialect.SqlServer,
        _ => DbDialect.MySql,
    };

    public static bool IsPostgreSql(this ISqlSugarClient db) => db.Dialect() == DbDialect.PostgreSql;

    /// <summary>标识符加引号：MySQL 反引号，PostgreSQL 双引号（保留大小写），SQL Server 方括号。</summary>
    public static string QuoteName(this ISqlSugarClient db, string name) => db.Dialect() switch
    {
        DbDialect.PostgreSql => "\"" + name.Replace("\"", "\"\"", StringComparison.Ordinal) + "\"",
        DbDialect.SqlServer => "[" + name.Replace("]", "]]", StringComparison.Ordinal) + "]",
        _ => "`" + name.Replace("`", "``", StringComparison.Ordinal) + "`",
    };

    /// <summary>
    /// <c>MyBatisUtils#findInSet</c>：参数值是否是逗号分隔列的一个元素。模板取自 <c>DbTypeEnum</c> 的 MY_SQL、POSTGRE_SQL 与 SQL_SERVER；
    /// <paramref name="parameter"/> 是带 @ 的参数名，<paramref name="column"/> 是列名。
    /// </summary>
    public static string FindInSet(this ISqlSugarClient db, string parameter, string column) => db.Dialect() switch
    {
        DbDialect.PostgreSql => $"POSITION(',' || CAST({parameter} AS VARCHAR) || ',' IN ',' || {column} || ',') > 0",
        DbDialect.SqlServer => $"CHARINDEX(',' + CAST({parameter} AS varchar(255)) + ',', ',' + {column} + ',') > 0",
        _ => $"FIND_IN_SET({parameter}, {column}) <> 0",
    };
}
