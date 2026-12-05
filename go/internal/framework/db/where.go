package db

import (
	"time"

	"gorm.io/gorm"
)

// 对应 yudao LambdaQueryWrapperX 的「有值才加条件」。column 由 repo 写死，不接受外部输入。

// LikeIfPresent likeIfPresent：值非空串时加 `column LIKE '%值%'`（与 MyBatis-Plus 一样不转义 % 与 _）。
func LikeIfPresent(query *gorm.DB, column string, value *string) *gorm.DB {
	if value == nil || *value == "" {
		return query
	}
	return query.Where(column+" LIKE ?", "%"+*value+"%")
}

// EqIfPresent eqIfPresent：值非 nil（字符串还要非空串）时加 `column = 值`。
func EqIfPresent[T comparable](query *gorm.DB, column string, value *T) *gorm.DB {
	if value == nil {
		return query
	}
	if text, ok := any(*value).(string); ok && text == "" {
		return query
	}
	return query.Where(column+" = ?", *value)
}

// InIfPresent inIfPresent：集合非空时加 `column IN (...)`。
func InIfPresent[T any](query *gorm.DB, column string, values []T) *gorm.DB {
	if len(values) == 0 {
		return query
	}
	return query.Where(column+" IN ?", values)
}

// BetweenIfPresent betweenIfPresent：两端都有时 BETWEEN，只有一端时 >= 或 <=。
func BetweenIfPresent(query *gorm.DB, column string, from, to *time.Time) *gorm.DB {
	switch {
	case from != nil && to != nil:
		return query.Where(column+" BETWEEN ? AND ?", *from, *to)
	case from != nil:
		return query.Where(column+" >= ?", *from)
	case to != nil:
		return query.Where(column+" <= ?", *to)
	}
	return query
}
