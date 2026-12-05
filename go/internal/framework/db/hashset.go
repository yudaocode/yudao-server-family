package db

import "sort"

// HashSetOrder 按 Java `new HashSet<Long>()` 逐个 add 后的遍历顺序返回去重后的编号。
//
// Java 接口里的 `Set<Long>`（CollectionUtils.convertSet、Jackson 反序列化的 Set）都是逐个 add 的 HashSet，
// 序列化成 JSON 数组时按桶序输出：桶下标为 `spread(Long#hashCode) & (容量-1)`，同桶按插入顺序；
// 容量从 16 起，元素数超过容量的 0.75 时翻倍（扩容拆桶保持相对顺序）。不考虑同桶超过 8 个时的树化。
func HashSetOrder(values []int64) []int64 {
	seen := make(map[int64]bool, len(values))
	unique := make([]int64, 0, len(values))
	for _, value := range values {
		if !seen[value] {
			seen[value] = true
			unique = append(unique, value)
		}
	}
	capacity := 16
	for len(unique) > capacity*3/4 {
		capacity *= 2
	}
	mask := uint32(capacity - 1)
	bucket := func(value int64) uint32 {
		h := uint32(uint64(value) ^ (uint64(value) >> 32))
		return (h ^ (h >> 16)) & mask
	}
	sort.SliceStable(unique, func(i, j int) bool { return bucket(unique[i]) < bucket(unique[j]) })
	return unique
}
