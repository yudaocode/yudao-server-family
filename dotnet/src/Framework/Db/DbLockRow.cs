namespace Yudao.Framework.Db;

/// <summary>
/// <see cref="DbNamedLock"/> 在 OceanBase 上占位行所在的表：table 的主键为 id，columns 是除 id 外没有默认值的非空列，都写入 '0'。
/// 占位行在同一事务里插入并删除，不会留在表里。
/// </summary>
public sealed class DbLockRow(string table, params string[] columns)
{
    internal string InsertSql { get; } = "INSERT INTO " + table + " (" + string.Join(", ", ["id", .. columns]) + ") VALUES (@id"
        + string.Concat(Enumerable.Repeat(", '0'", columns.Length)) + ")";

    internal string DeleteSql { get; } = "DELETE FROM " + table + " WHERE id = @id";
}
