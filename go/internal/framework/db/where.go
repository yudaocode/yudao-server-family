package db

import (
	"strings"
	"time"
	"unicode"

	"gorm.io/gorm"
)

// 对应 yudao LambdaQueryWrapperX 的「有值才加条件」。column 由 repo 写死，不接受外部输入。

// LikeIfPresent likeIfPresent：值有文字（Spring StringUtils.hasText，纯空白不算）时加 `column LIKE '%值%'`，值保留首尾
// 空白原样匹配（与 MyBatis-Plus 一样不转义 % 与 _）。
func LikeIfPresent(query *gorm.DB, column string, value *string) *gorm.DB {
	if value == nil || !hasText(*value) {
		return query
	}
	return query.Where(column+" LIKE ?", "%"+*value+"%")
}

// HasText Spring StringUtils.hasText（MyBatis-Plus StringUtils.isBlank 取反）：含有任一不是 Character.isWhitespace
// 的字符。JacksonTypeHandler 等读取 JSON 列时按它判断空白文本。
func HasText(value string) bool { return hasText(value) }

// hasText Spring StringUtils.hasText：含有任一不是 Character.isWhitespace 的字符。
func hasText(value string) bool {
	return strings.ContainsFunc(value, func(r rune) bool { return !javaWhitespace(r) })
}

// javaWhitespace Java Character.isWhitespace：Unicode 空白（不含不换行空格 U+00A0、U+2007、U+202F）与 U+001C–U+001F
// （与 web 包的同名判断一致）。
func javaWhitespace(r rune) bool {
	switch r {
	case '\u00A0', '\u2007', '\u202F':
		return false
	case '\t', '\n', '\u000B', '\f', '\r', '\u001C', '\u001D', '\u001E', '\u001F':
		return true
	}
	return unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp)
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
