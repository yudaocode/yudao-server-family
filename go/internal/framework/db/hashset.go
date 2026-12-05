package db

import "sort"

// HashSetOrder 按 Java `new HashSet<Long>()` 逐个 add 后的遍历顺序返回去重后的编号。
//
// Java 接口里的 `Set<Long>`（CollectionUtils.convertSet、Jackson 反序列化的 Set）都是逐个 add 的 HashSet，
// 序列化成 JSON 数组时按桶序输出：桶下标为 `spread(Long#hashCode) & (容量-1)`，同桶按插入顺序；
// 容量从 16 起，元素数超过容量的 0.75 时翻倍（扩容拆桶保持相对顺序）。
//
// 已知边界（不模拟）：同一个桶里放到第 9 个元素时，Java 在容量小于 64 时提前翻倍、容量达到 64 时把该桶树化，
// 两种情况的遍历顺序都与这里不同。例如 {16,32,...,144} 九个编号在容量 16 时同在 0 号桶，Java 提前扩到 32，
// 遍历为 [32,64,96,128,16,48,80,112,144]，这里仍是插入顺序（实测见 output/go/spring-probe/result-hashset.log）。
// 只有大量编号对容量同余时才会遇到；影响的只是集合在 JSON 里的顺序与套餐菜单是否「变化」的逐个比较。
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
