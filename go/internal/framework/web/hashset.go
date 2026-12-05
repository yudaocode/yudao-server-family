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
