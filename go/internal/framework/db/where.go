package db

import (
	"encoding/json"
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

// LikeTextIfPresent 日期、日期时间列的 likeIfPresent（代码生成里 DATE、DATETIME 列选了 LIKE 条件）：按列的文本形式
// 包含匹配。MySQL 隐式转换为 `yyyy-MM-dd`、`yyyy-MM-dd HH:mm:ss` 再比较；PostgreSQL 没有 date、timestamp 到 text 的
// 隐式转换（`date ~~ unknown`，42883，修订前系统异常），先 `CAST(列 AS TEXT)`，默认 DateStyle（ISO）下文本形式相同。
func LikeTextIfPresent(query *gorm.DB, column string, value *string) *gorm.DB {
	if value == nil || !hasText(*value) {
		return query
	}
	if IsPostgres(query) {
		return query.Where("CAST("+column+" AS TEXT) LIKE ?", "%"+*value+"%")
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

// NeIfPresent neIfPresent：与 EqIfPresent 相同的取值规则（ObjectUtil.isNotEmpty），加 `column <> 值`。
func NeIfPresent[T comparable](query *gorm.DB, column string, value *T) *gorm.DB {
	if value == nil {
		return query
	}
	if text, ok := any(*value).(string); ok && text == "" {
		return query
	}
	return query.Where(column+" <> ?", *value)
}

// CompareIfPresent gtIfPresent、geIfPresent、ltIfPresent、leIfPresent：值非 nil 时加 `column op 值`。op 只能是
// `>`、`>=`、`<`、`<=`，由生成的代码写死。
func CompareIfPresent[T any](query *gorm.DB, column, op string, value *T) *gorm.DB {
	if value == nil {
		return query
	}
	switch op {
	case ">", ">=", "<", "<=":
	default:
		panic("CompareIfPresent 不支持的比较符：" + op)
	}
	return query.Where(column+" "+op+" ?", *value)
}

// JSONArrayContainsIfPresent 代码生成的多选字段（JSON 数组文本）按「包含该元素」查询：值非空时匹配
// `[值]`、`[值,…`、`…,值,…`、`…,值]` 四种位置（元素按 Jackson 输出，与 MyBatis-Plus 一样不转义 % 与 _）。
// negate 为 true 时（条件 !=）匹配「为 NULL 或不包含」。
func JSONArrayContainsIfPresent[T any](query *gorm.DB, column string, value *T, negate bool) *gorm.DB {
	if value == nil {
		return query
	}
	if text, ok := any(*value).(string); ok && text == "" {
		return query
	}
	var buf strings.Builder
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(*value); err != nil {
		query.AddError(err)
		return query
	}
	element := strings.TrimSuffix(buf.String(), "\n")
	contains := "(" + column + " = ? OR " + column + " LIKE ? OR " + column + " LIKE ? OR " + column + " LIKE ?)"
	args := []any{"[" + element + "]", "[" + element + ",%", "%," + element + ",%", "%," + element + "]"}
	if negate {
		return query.Where("("+column+" IS NULL OR NOT "+contains+")", args...)
	}
	return query.Where(contains, args...)
}
