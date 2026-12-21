namespace Yudao.Framework.Excel;

/// <summary>字典数据的一项，对应 Java <c>DictDataRespDTO</c> 里 Excel 转换用到的两个字段。</summary>
/// <param name="Value">字典键值。</param>
/// <param name="Label">字典标签。</param>
public sealed record DictDataItem(string Value, string Label);

/// <summary>
/// 字典数据来源，对应 Java <c>DictFrameworkUtils#getDictDataListByDictType</c>（DictDataApi）：由 System 模块实现并注册到 DI，
/// Infra 的导出才能用字典转换（Infra 不能引用 System）。
/// </summary>
public interface IDictDataSource
{
    /// <summary>
    /// 该字典类型的全部字典数据，<b>不看状态</b>（停用项也在内），按 sort 升序、同 sort 按编号升序（稳定排序）。
    /// 不存在的字典类型返回空列表。
    /// </summary>
    Task<IReadOnlyList<DictDataItem>> GetDictDataListAsync(string dictType, CancellationToken cancellationToken = default);
}
