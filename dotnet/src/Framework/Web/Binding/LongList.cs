namespace Yudao.Framework.Web.Binding;

/// <summary>
/// <c>@RequestParam List&lt;Long&gt;</c> 的转换结果。Spring 把去空白后为空的段转成 null 成员留在列表里，各接口在 Java 里
/// 对 null 成员的结果不同（按条件匹配不到行、校验时报不存在、写库时系统异常），由调用方按接口处理。
/// </summary>
public sealed class LongList
{
    public LongList(IReadOnlyList<long> values, int nullAt)
    {
        Values = values;
        NullAt = nullAt;
    }

    /// <summary>非 null 成员，保持原顺序。</summary>
    public IReadOnlyList<long> Values { get; }

    /// <summary>第一个 null 成员之前的非 null 成员个数；没有 null 成员时为 -1。</summary>
    public int NullAt { get; }

    /// <summary>是否含 null 成员。</summary>
    public bool HasNull => NullAt >= 0;

    /// <summary>空集合（单个空串 <c>ids=</c>）：没有任何成员，也没有 null 成员。</summary>
    public bool IsEmpty => Values.Count == 0 && NullAt < 0;

    /// <summary>第一个 null 成员之前的非 null 成员（Java 逐个处理时遇到 null 之前会处理的部分）。</summary>
    public IReadOnlyList<long> BeforeNull => NullAt < 0 ? Values : Values.Take(NullAt).ToList();
}
