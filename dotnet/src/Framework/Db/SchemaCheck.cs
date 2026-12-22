using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 启动时只读检查所需的表与列（information_schema：MySQL 取当前库 DATABASE()，PostgreSQL、SQL Server 取当前 schema），
/// 缺失即启动失败；不建表、不改表。
/// </summary>
public static class SchemaCheck
{
    public static async Task CheckColumnsAsync(ISqlSugarClient db, IReadOnlyDictionary<string, string[]> required)
    {
        var sql = db.Dialect() switch
        {
            DbDialect.PostgreSql => "SELECT CAST(table_name AS VARCHAR) AS \"TableName\", CAST(column_name AS VARCHAR) AS \"ColumnName\" "
                + "FROM information_schema.columns WHERE table_schema = current_schema()",
            DbDialect.SqlServer => "SELECT TABLE_NAME AS TableName, COLUMN_NAME AS ColumnName FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = SCHEMA_NAME()",
            _ => "SELECT TABLE_NAME AS TableName, COLUMN_NAME AS ColumnName FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()",
        };
        var rows = await db.Ado.SqlQueryAsync<ColumnRow>(sql).ConfigureAwait(false);
        var existing = rows.Select(row => (row.TableName.ToLowerInvariant(), row.ColumnName.ToLowerInvariant())).ToHashSet();
        var missing = new List<string>();
        foreach (var (table, columns) in required)
        {
            foreach (var column in columns)
            {
                if (!existing.Contains((table, column)))
                {
                    missing.Add(table + "." + column);
                }
            }
        }
        if (missing.Count > 0)
        {
            throw new InvalidOperationException("数据库缺少所需的表或列：" + string.Join(", ", missing));
        }
    }

    /// <summary>
    /// information_schema 查询结果。
    /// </summary>
    public sealed class ColumnRow
    {
        public string TableName { get; set; } = "";

        public string ColumnName { get; set; } = "";
    }
}
