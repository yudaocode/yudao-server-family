namespace Yudao.Framework.Common.Util;

/// <summary>
/// Java 接口里的 <c>Set&lt;Long&gt;</c>（CollectionUtils.convertSet、Jackson 反序列化的 Set）都是逐个 add 的 HashSet，序列化成 JSON
/// 数组时按桶序输出：桶下标为 <c>spread(Long#hashCode) &amp; (容量-1)</c>，同桶按插入顺序；容量从 16 起，元素数超过容量的 0.75 时翻倍。
/// 已知边界（不模拟）：同一个桶放到第 9 个元素时 Java 提前扩容或树化，遍历顺序与这里不同，只在大量编号对容量同余时出现。
/// </summary>
public static class HashSetUtils
{
    /// <summary>去重后按 Java HashSet 的遍历顺序排列。</summary>
    public static List<long> Order(IEnumerable<long> values)
    {
        var unique = new List<long>();
        var seen = new HashSet<long>();
        foreach (var value in values)
        {
            if (seen.Add(value))
            {
                unique.Add(value);
            }
        }
        var capacity = 16;
        while (unique.Count > capacity * 3 / 4)
        {
            capacity *= 2;
        }
        var mask = (uint)(capacity - 1);
        // OrderBy 是稳定排序：同桶保持插入顺序
        return unique.OrderBy(value => Bucket(value, mask)).ToList();
    }

    /// <summary>
    /// 含 null 成员的 Set&lt;Long&gt;：null 的哈希为 0（HashMap#hash(null)），落在 0 号桶，与其它 0 号桶成员按插入顺序排列。
    /// </summary>
    public static List<long?> OrderWithNulls(IEnumerable<long?> values)
    {
        var unique = new List<long?>();
        var seen = new HashSet<long>();
        var seenNull = false;
        foreach (var value in values)
        {
            if (value is { } number)
            {
                if (seen.Add(number))
                {
                    unique.Add(number);
                }
            }
            else if (!seenNull)
            {
                seenNull = true;
                unique.Add(null);
            }
        }
        var capacity = 16;
        while (unique.Count > capacity * 3 / 4)
        {
            capacity *= 2;
        }
        var mask = (uint)(capacity - 1);
        return unique.OrderBy(value => value is { } number ? Bucket(number, mask) : 0u).ToList();
    }

    private static uint Bucket(long value, uint mask)
    {
        var bits = (ulong)value;
        var hash = (uint)(bits ^ (bits >> 32));
        return (hash ^ (hash >> 16)) & mask;
    }
}
