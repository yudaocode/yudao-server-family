using SqlSugar;

namespace Yudao.Module.System.Dal;

/// <summary>
/// Java <c>BaseMapperX#selectOne</c> 的取一行语义：没有行得到 null，一行得到该行，多于一行 MyBatis 抛 <c>TooManyResultsException</c>，
/// 按系统异常（原表没有这些业务键的唯一索引，历史数据可能重复）。管理侧按名称、编码、账号查重都走这里。
/// </summary>
internal static class SelectOneQueries
{
    /// <param name="query">已带好条件与排序（多行时抛出，排序只影响诊断信息）。</param>
    /// <param name="what">异常文案里描述查询的文字，如「字典类型 type」。</param>
    public static async Task<T?> SelectOneAsync<T>(this ISugarQueryable<T> query, string what) where T : class
    {
        var rows = await query.Take(2).ToListAsync().ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException(what + " 对应多行（BaseMapperX#selectOne 期望一行，TooManyResultsException）"),
        };
    }
}
