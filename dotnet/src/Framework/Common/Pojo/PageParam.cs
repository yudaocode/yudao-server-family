using Yudao.Framework.Common.Validation;

namespace Yudao.Framework.Common.Pojo;

/// <summary>
/// Java PageParam：pageNo 从 1 开始，pageSize 默认 10、最大 200。查询对象继承它，由查询对象绑定器读取
/// （显式传空值得到 null，交给 @NotNull 校验；接口参数没有 @Valid 时不校验，见 <see cref="Web.FromQueryObjectAttribute"/>）。
/// </summary>
public class PageParam
{
    /// <summary>PAGE_SIZE_NONE：不分页，查全部（导出接口在校验后设置）。</summary>
    public const int PageSizeNone = -1;

    [NotNull("页码不能为空")]
    [Min(1, "页码最小值为 1")]
    public int? PageNo { get; set; } = 1;

    [NotNull("每页条数不能为空")]
    [Min(1, "每页条数最小值为 1")]
    [Max(200, "每页条数最大值为 200")]
    public int? PageSize { get; set; } = 10;
}

/// <summary>
/// Java PageResult：字段顺序与 Jackson 输出一致（按字段声明顺序 total、list，固定 Java 9be291b8 实跑响应为 <c>{"total":…,"list":[…]}</c>），
/// 空列表输出 []。
/// </summary>
public sealed class PageResult<T>
{
    public PageResult(IReadOnlyList<T> list, long total)
    {
        List = list;
        Total = total;
    }

    public long Total { get; }

    public IReadOnlyList<T> List { get; }

    /// <summary>转换列表元素。</summary>
    public PageResult<TResult> Map<TResult>(Func<T, TResult> convert) => new(List.Select(convert).ToList(), Total);
}
