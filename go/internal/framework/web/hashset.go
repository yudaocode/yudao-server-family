package web

import "yudao-server-family/go/internal/framework/db"

// LongSet 按 db.HashSetOrder 排好的 `Set<Long>` 响应字段；nil 保持 nil（JSON null）。
func LongSet(values []int64) []Long {
	if values == nil {
		return nil
	}
	ordered := db.HashSetOrder(values)
	result := make([]Long, len(ordered))
	for i, value := range ordered {
		result[i] = Long(value)
	}
	return result
}

// NullableLongSet 成员可能为 null 的 `Set<Long>` 响应字段（db.NullableLongSet 已按 HashSet 顺序排好），null 成员输出 null；
// nil 保持 nil（JSON null）。
func NullableLongSet(values db.NullableLongSet) []*Long {
	if values == nil {
		return nil
	}
	ordered := db.HashSetOrderNullable(values)
	result := make([]*Long, len(ordered))
	for i, value := range ordered {
		if value != nil {
			v := Long(*value)
			result[i] = &v
		}
	}
	return result
}
