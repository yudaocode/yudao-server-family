/**
 * 按 Java `new HashSet<Long>()` 逐个 add 后的遍历顺序返回去重后的编号。
 *
 * Java 接口里的 `Set<Long>`（CollectionUtils.convertSet、Jackson 反序列化的 Set）都是逐个 add 的 HashSet，
 * 序列化成 JSON 数组时按桶序输出：桶下标为 `spread(Long#hashCode) & (容量-1)`，同桶按插入顺序；
 * 容量从 16 起，元素数超过容量的 0.75 时翻倍（扩容拆桶保持相对顺序）。
 *
 * 已知边界（不模拟，与 Go 相同）：同一个桶里放到第 9 个元素时，Java 在容量小于 64 时提前翻倍、容量达到 64 时把该桶
 * 树化，两种情况的遍历顺序都与这里不同；只有大量编号对容量同余时才会遇到。
 *
 * null 成员（Java 写入的历史 JSON 集合）按 `HashMap.hash(null) = 0` 放在 0 号桶。
 */
export function hashSetOrder<T extends bigint | null>(values: readonly T[]): T[] {
  const unique = [...new Set(values)];
  let capacity = 16;
  while (unique.length > (capacity * 3) / 4) {
    capacity *= 2;
  }
  const mask = capacity - 1;
  const bucket = (value: T): number => {
    if (value === null) {
      return 0;
    }
    const bits = BigInt.asUintN(64, value);
    const hash = Number(BigInt.asUintN(32, bits ^ (bits >> 32n)));
    return ((hash ^ (hash >>> 16)) & mask) >>> 0;
  };
  const buckets = new Map(unique.map((value) => [value, bucket(value)]));
  return unique.sort((a, b) => (buckets.get(a) ?? 0) - (buckets.get(b) ?? 0));
}

/** JacksonTypeHandler 写 `Set<Long>` 列的 JSON 文本：按 {@link hashSetOrder} 的顺序，null 成员写成 `null`。 */
export function longSetJson(values: ReadonlyArray<bigint | null>): string {
  return `[${hashSetOrder(values).map((value) => (value === null ? 'null' : String(value))).join(',')}]`;
}
