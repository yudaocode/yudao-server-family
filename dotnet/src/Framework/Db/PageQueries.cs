using SqlSugar;
using Yudao.Framework.Common.Pojo;

namespace Yudao.Framework.Db;

/// <summary>
/// 分页查询，对应 BaseMapperX#selectPage + MyBatis-Plus 分页插件 + MyBatisUtils#buildPage。
/// </summary>
public static class PageQueries
{
    /// <summary>
    /// 先 COUNT，为 0 时不查列表；<see cref="PageParam.PageSizeNone"/> 时查全部、总数取列表长度（PageUtils#buildPageResult）。
    /// pageNo 小于 1 时偏移按 0；pageSize 为 0 时列表为空。以下只有不做 @Valid 校验的接口会遇到：pageSize 为 null，或不是
    /// PageSizeNone 时 pageNo 为 null，按系统异常（buildPage 拆箱 NPE）；pageSize 为其它负数时分页插件不统计总数、
    /// 不加 LIMIT，查全部、总数为 0。
    /// </summary>
    /// <param name="query">每次调用返回一个新的、已经加好条件的查询（COUNT 与列表各用一个）。</param>
    /// <param name="order">追加排序。</param>
    public static async Task<PageResult<T>> SelectPageAsync<T>(Func<ISugarQueryable<T>> query, PageParam page,
        Func<ISugarQueryable<T>, ISugarQueryable<T>> order)
    {
        if (page.PageSize == PageParam.PageSizeNone)
        {
            var all = await order(query()).ToListAsync().ConfigureAwait(false);
            return new PageResult<T>(all, all.Count);
        }
        if (page.PageSize is not { } pageSize || page.PageNo is not { } pageNo)
        {
            throw new InvalidOperationException("分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）");
        }
        if (pageSize < 0)
        {
            return new PageResult<T>(await order(query()).ToListAsync().ConfigureAwait(false), 0);
        }
        var total = (long)await query().CountAsync().ConfigureAwait(false);
        if (total == 0 || pageSize == 0)
        {
            return new PageResult<T>([], total);
        }
        var offset = pageNo > 0 ? (long)(pageNo - 1) * pageSize : 0;
        if (offset >= total)
        {
            return new PageResult<T>([], total);
        }
        var list = await order(query()).Skip((int)offset).Take(pageSize).ToListAsync().ConfigureAwait(false);
        return new PageResult<T>(list, total);
    }
}
