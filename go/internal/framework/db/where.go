package db

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"
	"unicode"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"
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

// LikeDateIfPresent DATE 列的 likeIfPresent（代码生成里 DATE 列选了 LIKE 条件；固定 Java 的 mapper 调
// likeIfPresent(String)、传 LocalDate 编译不过，没有 Java 结果）：值按文本绑定，对列显式格式化成的 `yyyy-MM-dd` 做包含
// 匹配——MySQL `DATE_FORMAT(列, '%Y-%m-%d')`，PostgreSQL `to_char(列, 'YYYY-MM-DD')`，SQL Server `CONVERT` 样式 23，不随会话的 DateStyle 变化（r18
// 之前 PostgreSQL 用 `CAST(列 AS TEXT)`，`SQL, DMY` 会话下文本为 `02/01/2000`，ISO 写法查不到）。列为 NULL 不命中。
// PostgreSQL 的年份按 ISO（同 Java LocalDate#toString 与 db.LocalDateValue）写出：to_char 的 YYYY 不带纪元，公元前 1 年
// 与公元 1 年都写成 0001（查 `0000-01-01` 不命中、查 `0001-01-01` 两行都命中）；这里公元前 1 年为 0000、公元前 n 年为
// -(n-1) 补足 4 位，超过 9999 年带 `+`（postgresISODate）。MySQL 的 DATE 没有公元前，0000 年照 DATE_FORMAT 写出。
func LikeDateIfPresent(query *gorm.DB, column string, value *string) *gorm.DB {
	return likeFormatted(query, "DATE_FORMAT("+column+", '%Y-%m-%d')", postgresISODate(column, "-MM-DD"),
		"CONVERT(varchar(10), "+column+", 23)", value)
}

// postgresISODate PostgreSQL 把列格式化成 ISO 年份（见 LikeDateIfPresent）加 rest（to_char 模式，以 `-MM` 开头）。
func postgresISODate(column, rest string) string {
	year := "EXTRACT(YEAR FROM " + column + ")"
	return "(CASE WHEN " + year + " > 9999 THEN '+' || to_char(" + column + ", 'FMYYYY')" +
		" WHEN " + year + " > 0 THEN to_char(" + column + ", 'YYYY')" +
		" WHEN " + year + " = -1 THEN '0000'" +
		" ELSE '-' || lpad(CAST(-1 - " + year + " AS INTEGER)::text, 4, '0') END || to_char(" + column + ", '" + rest + "'))"
}

// LikeDateTimeIfPresent DATETIME 列的 likeIfPresent（同 LikeDateIfPresent，Java 同样编译不过）：对列显式格式化到
// 微秒的 `yyyy-MM-dd HH:mm:ss.ffffff` 做包含匹配——MySQL `DATE_FORMAT(列, '%Y-%m-%d %H:%i:%s.%f')`，PostgreSQL
// `to_char(列, 'YYYY-MM-DD HH24:MI:SS.US')`，SQL Server `CONVERT` 样式 121（第 7 位小数截去，不能先转 datetime2(6)，那样会进位）。小数固定 6 位，与列的小数位数和会话设置无关，两库对同一值命中相同：
// `.1`、`.100000` 都命中 `.100000`（r18 之前 PostgreSQL 的文本去掉小数尾零，`.100000` 只在 MySQL 命中），
// `12:00:00` 命中这一秒内任意小数，带 `T` 的写法不命中。
func LikeDateTimeIfPresent(query *gorm.DB, column string, value *string) *gorm.DB {
	return likeFormatted(query, "DATE_FORMAT("+column+", '%Y-%m-%d %H:%i:%s.%f')",
		postgresISODate(column, "-MM-DD HH24:MI:SS.US"),
		"CONVERT(varchar(26), CAST("+column+" AS datetime2(7)), 121)", value)
}

func likeFormatted(query *gorm.DB, mysqlExpr, postgresExpr, sqlServerExpr string, value *string) *gorm.DB {
	if value == nil || !hasText(*value) {
		return query
	}
	expr := mysqlExpr
	if IsPostgres(query) {
		expr = postgresExpr
	} else if IsSQLServer(query) {
		expr = sqlServerExpr
	}
	return query.Where(expr+" LIKE ?", "%"+*value+"%")
}

// LikeTextIfPresent r18 之前代码生成里 DATE、DATETIME 列 LIKE 条件用的函数，留给已生成的代码：MySQL 按列的隐式文本，
// PostgreSQL 先 `CAST(列 AS TEXT)`——文本随 DateStyle 变化，timestamp 去掉小数尾零，两库对同一值可能命中不同。新生成
// 的代码用 LikeDateIfPresent、LikeDateTimeIfPresent，已生成的需要重新生成。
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

// LocalDate 代码生成里 DATE 列（Java LocalDate）查询条件的绑定值：一个日历日期（ISO 纪年，0 年即公元前 1 年），绑定时
// 按连接的方言写成日期文本（GormValue），与 MyBatis LocalDateTypeHandler 的 setObject(LocalDate) 一样只传日期、不经过
// 时区换算：MySQL 为 `yyyy-MM-dd`（`0000-01-01` 照写，MySQL 的 DATE 有 0 年）；PostgreSQL 为 `yyyy-MM-dd`，公元前
// （年 ≤ 0）按纪年写成 `YYYY-MM-DD BC`（年为 1 - 年，0 年为 `0001-01-01 BC`），同 pgjdbc 42.7.14
// TimestampUtils#toString(LocalDate)（appendEra 对 IsoEra.BCE 追加 ` BC`，javap 核对）——PostgreSQL 的日期没有 0 年，
// `0000-01-01` 报日期越界（92acd26 两库都写 `yyyy-MM-dd`：MySQL 的零年从 60afe45 的 500 修好，PostgreSQL 的 1 BC 从
// 可查询退成 500；独立复核 test/go/92acd26-零年生成查询与Java双库对照.md，固定 Java 两库 JDBC 都命中零年那行）。
type LocalDate struct {
	year  int
	month time.Month
	day   int
}

// GormValue gorm.Valuer：按 query 的方言给出 `?` 的绑定文本。
func (d LocalDate) GormValue(_ context.Context, query *gorm.DB) clause.Expr {
	return clause.Expr{SQL: "?", Vars: []any{d.text(IsPostgres(query))}}
}

func (d LocalDate) text(postgres bool) string {
	if postgres && d.year <= 0 {
		return fmt.Sprintf("%04d-%02d-%02d BC", 1-d.year, int(d.month), d.day)
	}
	return time.Date(d.year, d.month, d.day, 0, 0, 0, 0, time.UTC).Format(time.DateOnly)
}

// LocalDateValue 代码生成里 DATE 列查询条件的绑定值（nil 仍为 nil）：t 在它自身时区里的日期，按 LocalDate 的方言文本
// 绑定。直接传 time.Time 时，MySQL 驱动按连接时区写成 `yyyy-MM-dd HH:mm:ss`、与 DATE 列按日期时间比较，PostgreSQL 驱动
// 取它的日期：零点落在夏令时间隙的那天（America/Havana 2024-03-10），查询值不是零点，60afe45 的等值与 BETWEEN 在 MySQL
// 查不到这一天、在 PostgreSQL 查成前一天（固定 Java 两库 JDBC 实跑都是这一天的行）。查询值由 web.Params 的 LocalDate 系列
// 给出，落在这一天之内。文本在 MySQL 与 DATE 列按日期比较，在 PostgreSQL 按参数推断的 date 类型解析。r23 之前返回
// `*string`（两库都是 `yyyy-MM-dd`），已生成的代码照常编译。
func LocalDateValue(t *time.Time) *LocalDate {
	if t == nil {
		return nil
	}
	return &LocalDate{year: t.Year(), month: t.Month(), day: t.Day()}
}

// BetweenLocalDateIfPresent DATE 列的 betweenIfPresent（代码生成 pageReqVO.vm 的 LocalDate[]）：两端按 LocalDateValue
// 绑定，其余同 BetweenIfPresent。
func BetweenLocalDateIfPresent(query *gorm.DB, column string, from, to *time.Time) *gorm.DB {
	low, high := LocalDateValue(from), LocalDateValue(to)
	switch {
	case low != nil && high != nil:
		return query.Where(column+" BETWEEN ? AND ?", *low, *high)
	case low != nil:
		return query.Where(column+" >= ?", *low)
	case high != nil:
		return query.Where(column+" <= ?", *high)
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
	// SQL Server 的 LIKE 把 `[` 当字符集的开头，字面的 `[` 写成 `[[]`
	open := "["
	if IsSQLServer(query) {
		open = "[[]"
	}
	args := []any{"[" + element + "]", open + element + ",%", "%," + element + ",%", "%," + element + "]"}
	if negate {
		return query.Where("("+column+" IS NULL OR NOT "+contains+")", args...)
	}
	return query.Where(contains, args...)
}
