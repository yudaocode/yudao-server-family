package db

import (
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"gorm.io/driver/mysql"
	"gorm.io/driver/postgres"
	"gorm.io/gorm"
)

func dryRun(t *testing.T) *gorm.DB {
	t.Helper()
	// 只生成 SQL：不 ping、指向不可连接的地址，避免碰到本机的数据库
	gdb, err := gorm.Open(mysql.New(mysql.Config{DSN: "dry:run@tcp(127.0.0.1:1)/dry", SkipInitializeWithVersion: true}),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	return gdb
}

// LambdaQueryWrapperX#likeIfPresent 用 StringUtils.hasText：纯空白（Character.isWhitespace）不加条件，有文字时原样匹配。
func TestLikeIfPresentHasText(t *testing.T) {
	text := func(value string) *string { return &value }
	cases := []struct {
		value *string
		like  bool
	}{
		{nil, false},
		{text(""), false},
		{text(" \t\n　\u001F"), false},
		{text(" "), true}, // 不换行空格不是 Java 空白
		{text(" a "), true},
	}
	for _, item := range cases {
		var rows []map[string]any
		stmt := LikeIfPresent(dryRun(t).Table("t"), "name", item.value).Find(&rows).Statement
		sql := stmt.SQL.String()
		if strings.Contains(sql, "LIKE") != item.like {
			t.Errorf("%q: %s", deref(item.value), sql)
		}
		if item.like && stmt.Vars[0] != "%"+*item.value+"%" {
			t.Errorf("%q: 参数 %v", *item.value, stmt.Vars)
		}
	}
}

// LikeTextIfPresent：日期列的 LIKE 在 PostgreSQL 先转 text（date ~~ unknown 不存在），MySQL 原样；空白不加条件。
// 两库的实际结果见 e2e/go/test_infra_codegen_generated.py 的 test_date_query_like。
func TestLikeTextIfPresent(t *testing.T) {
	pg, err := gorm.Open(postgres.New(postgres.Config{DSN: "host=127.0.0.1 port=1 user=dry dbname=dry"}),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	value, blank := "2000-01", " "
	for _, c := range []struct {
		gdb   *gorm.DB
		value *string
		want  string
	}{
		{dryRun(t), &value, "birth_date LIKE ?"},
		{pg, &value, "CAST(birth_date AS TEXT) LIKE $1"},
		{pg, &blank, ""},
		{pg, nil, ""},
	} {
		var rows []map[string]any
		stmt := LikeTextIfPresent(c.gdb.Table("t"), "birth_date", c.value).Find(&rows).Statement
		sql := stmt.SQL.String()
		if c.want == "" && strings.Contains(sql, "LIKE") || c.want != "" && (!strings.Contains(sql, c.want) || stmt.Vars[0] != "%2000-01%") {
			t.Errorf("%s %q：%s %v", c.gdb.Dialector.Name(), deref(c.value), sql, stmt.Vars)
		}
	}
}

// LikeDateIfPresent、LikeDateTimeIfPresent：两库都对显式格式化的列文本做包含匹配（不随 PostgreSQL 的 DateStyle 变化，
// DATETIME 固定 6 位小数），值原样加 %；空白不加条件。两库实际命中见 test_infra_codegen_generated.py 的 test_date_query_like
// （含 PostgreSQL `SQL, DMY` 会话与微秒值）。
func TestLikeFormattedIfPresent(t *testing.T) {
	pg, err := gorm.Open(postgres.New(postgres.Config{DSN: "host=127.0.0.1 port=1 user=dry dbname=dry"}),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	value, blank := ".1", " "
	for _, c := range []struct {
		gdb   *gorm.DB
		like  func(*gorm.DB, string, *string) *gorm.DB
		value *string
		want  string
	}{
		{dryRun(t), LikeDateIfPresent, &value, "DATE_FORMAT(c, '%Y-%m-%d') LIKE ?"},
		{pg, LikeDateIfPresent, &value, postgresISODate("c", "-MM-DD") + " LIKE $1"},
		{dryRun(t), LikeDateTimeIfPresent, &value, "DATE_FORMAT(c, '%Y-%m-%d %H:%i:%s.%f') LIKE ?"},
		{pg, LikeDateTimeIfPresent, &value, postgresISODate("c", "-MM-DD HH24:MI:SS.US") + " LIKE $1"},
		{pg, LikeDateIfPresent, &blank, ""},
		{dryRun(t), LikeDateTimeIfPresent, nil, ""},
	} {
		var rows []map[string]any
		stmt := c.like(c.gdb.Table("t"), "c", c.value).Find(&rows).Statement
		sql := stmt.SQL.String()
		if c.want == "" && strings.Contains(sql, "LIKE") || c.want != "" && (!strings.Contains(sql, c.want) || stmt.Vars[0] != "%.1%") {
			t.Errorf("%s %q：%s %v", c.gdb.Dialector.Name(), deref(c.value), sql, stmt.Vars)
		}
	}
}

// postgresISODate 在真实 PostgreSQL 上按 ISO 年份写出（同 Java LocalDate#toString）：公元前 1 年为 0000，公元前 2 年为
// -0001，公元 1 年、9999 年照常，10000 年带 `+`；DATETIME 同样只换年份。只在设置 YUDAO_TEST_POSTGRES_URL 时运行，不建表。
func TestPostgresISODateLive(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_POSTGRES_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_POSTGRES_URL")
	}
	gdb := openLockTestDB(t, rawURL, 1)
	for literal, want := range map[string]string{
		"DATE '0001-01-02 BC'": "0000-01-02",
		"DATE '0002-12-31 BC'": "-0001-12-31",
		"DATE '0001-01-01'":    "0001-01-01",
		"DATE '2024-02-29'":    "2024-02-29",
		"DATE '9999-12-31'":    "9999-12-31",
		"DATE '10000-01-01'":   "+10000-01-01",
	} {
		var got string
		if err := gdb.Raw("SELECT " + postgresISODate(literal, "-MM-DD")).Scan(&got).Error; err != nil {
			t.Fatal(err)
		}
		if got != want {
			t.Errorf("%s：%q，期望 %q", literal, got, want)
		}
	}
	var got string
	column := "TIMESTAMP '0001-03-04 05:06:07.1 BC'"
	if err := gdb.Raw("SELECT " + postgresISODate(column, "-MM-DD HH24:MI:SS.US")).Scan(&got).Error; err != nil {
		t.Fatal(err)
	}
	if got != "0000-03-04 05:06:07.100000" {
		t.Errorf("%s：%q", column, got)
	}
}

func deref(value *string) string {
	if value == nil {
		return "<nil>"
	}
	return *value
}

// JacksonTypeHandler：NULL 与空白文本读成 null，`[]` 读成空集合。
func TestLongSetScanBlankIsNil(t *testing.T) {
	for _, value := range []any{nil, "", []byte("  "), " \n"} {
		set := LongSet{1}
		if err := set.Scan(value); err != nil || set != nil {
			t.Errorf("%q: %v %v", value, set, err)
		}
	}
	var set LongSet
	if err := set.Scan("[]"); err != nil || set == nil || len(set) != 0 {
		t.Errorf("[]: %#v %v", set, err)
	}
	if err := set.Scan("[2,1,2]"); err != nil || len(set) != 2 {
		t.Errorf("[2,1,2]: %v %v", set, err)
	}
	if err := set.Scan(" x"); err == nil {
		t.Error("非 JSON 文本应报错")
	}
}

// 代码生成的查询条件：neIfPresent 与 eqIfPresent 一样跳过 null 与空串；gt/ge/lt/le 只跳过 null。
func TestCompareConditions(t *testing.T) {
	text := func(value string) *string { return &value }
	number := int32(3)
	cases := []struct {
		query *gorm.DB
		want  string
		vars  []any
	}{
		{NeIfPresent(dryRun(t).Table("t"), "name", text("")), "SELECT * FROM `t`", nil},
		{NeIfPresent(dryRun(t).Table("t"), "name", text("a")), "SELECT * FROM `t` WHERE name <> ?", []any{"a"}},
		{CompareIfPresent(dryRun(t).Table("t"), "name", ">=", text("")), "SELECT * FROM `t` WHERE name >= ?", []any{""}},
		{CompareIfPresent[int32](dryRun(t).Table("t"), "n", "<", nil), "SELECT * FROM `t`", nil},
		{CompareIfPresent(dryRun(t).Table("t"), "n", "<", &number), "SELECT * FROM `t` WHERE n < ?", []any{int32(3)}},
	}
	for i, item := range cases {
		var rows []map[string]any
		stmt := item.query.Find(&rows).Statement
		if stmt.SQL.String() != item.want || len(stmt.Vars) != len(item.vars) {
			t.Errorf("%d: %s %v", i, stmt.SQL.String(), stmt.Vars)
			continue
		}
		for j := range item.vars {
			if stmt.Vars[j] != item.vars[j] {
				t.Errorf("%d: %v", i, stmt.Vars)
			}
		}
	}
}

// TestLocalDateConditions 生成代码 DATE 列的条件按日期文本绑定（同 MyBatis LocalDateTypeHandler 的 setObject(LocalDate)）：
// 取值自身时区的日期，不按连接时区换算；BETWEEN 只有一端时 >= 或 <=。
func TestLocalDateConditions(t *testing.T) {
	havana, err := time.LoadLocation("America/Havana")
	if err != nil {
		t.Fatal(err)
	}
	// Havana 2024-03-10 零点不存在，这一天的开始时刻为 01:00（web.Params 给出的取值）
	start := time.Date(2024, 3, 10, 1, 0, 0, 0, havana)
	day := LocalDateValue(&start)
	if day == nil || day.text(false) != "2024-03-10" || day.text(true) != "2024-03-10" || LocalDateValue(nil) != nil {
		t.Fatalf("LocalDateValue：%v", day)
	}
	cases := []struct {
		query *gorm.DB
		want  string
		vars  []any
	}{
		{EqIfPresent(dryRun(t).Table("t"), "d", LocalDateValue(&start)), "SELECT * FROM `t` WHERE d = ?", []any{"2024-03-10"}},
		{EqIfPresent(dryRun(t).Table("t"), "d", LocalDateValue(nil)), "SELECT * FROM `t`", nil},
		{BetweenLocalDateIfPresent(dryRun(t).Table("t"), "d", &start, &start), "SELECT * FROM `t` WHERE d BETWEEN ? AND ?",
			[]any{"2024-03-10", "2024-03-10"}},
		{BetweenLocalDateIfPresent(dryRun(t).Table("t"), "d", &start, nil), "SELECT * FROM `t` WHERE d >= ?", []any{"2024-03-10"}},
		{BetweenLocalDateIfPresent(dryRun(t).Table("t"), "d", nil, &start), "SELECT * FROM `t` WHERE d <= ?", []any{"2024-03-10"}},
		{BetweenLocalDateIfPresent(dryRun(t).Table("t"), "d", nil, nil), "SELECT * FROM `t`", nil},
	}
	for i, item := range cases {
		var rows []map[string]any
		stmt := item.query.Find(&rows).Statement
		if stmt.SQL.String() != item.want || len(stmt.Vars) != len(item.vars) {
			t.Errorf("%d: %s %v", i, stmt.SQL.String(), stmt.Vars)
			continue
		}
		for j := range item.vars {
			if stmt.Vars[j] != item.vars[j] {
				t.Errorf("%d: %v", i, stmt.Vars)
			}
		}
	}
}

// TestLocalDateEra 公元前的日期按方言写（r23，92acd26 复核 P2）：MySQL 的 0 年照写 `0000-01-01`；PostgreSQL 没有 0 年，
// 照 pgjdbc TimestampUtils#toString(LocalDate) 按纪年写 `0001-01-01 BC`（-1 年为 `0002-12-31 BC`），公元 1 年两库都是
// `0001-01-01`。两库的真实查询在 E2E test_infra_codegen_generated.py 的 test_date_query_eq、test_date_query_between。
func TestLocalDateEra(t *testing.T) {
	pg, err := gorm.Open(postgres.New(postgres.Config{DSN: "host=127.0.0.1 port=1 user=dry dbname=dry"}),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	zero := time.Date(0, 1, 1, 0, 0, 0, 0, time.UTC)
	minusOne := time.Date(-1, 12, 31, 0, 0, 0, 0, time.UTC)
	one := time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC)
	for i, c := range []struct {
		query *gorm.DB
		want  string
		vars  []any
	}{
		{EqIfPresent(dryRun(t).Table("t"), "d", LocalDateValue(&zero)), "SELECT * FROM `t` WHERE d = ?", []any{"0000-01-01"}},
		{EqIfPresent(pg.Table("t"), "d", LocalDateValue(&zero)), `SELECT * FROM "t" WHERE d = $1`, []any{"0001-01-01 BC"}},
		{NeIfPresent(pg.Table("t"), "d", LocalDateValue(&minusOne)), `SELECT * FROM "t" WHERE d <> $1`, []any{"0002-12-31 BC"}},
		{CompareIfPresent(pg.Table("t"), "d", ">=", LocalDateValue(&one)), `SELECT * FROM "t" WHERE d >= $1`, []any{"0001-01-01"}},
		{BetweenLocalDateIfPresent(dryRun(t).Table("t"), "d", &zero, &one), "SELECT * FROM `t` WHERE d BETWEEN ? AND ?",
			[]any{"0000-01-01", "0001-01-01"}},
		{BetweenLocalDateIfPresent(pg.Table("t"), "d", &zero, &one), `SELECT * FROM "t" WHERE d BETWEEN $1 AND $2`,
			[]any{"0001-01-01 BC", "0001-01-01"}},
		{BetweenLocalDateIfPresent(pg.Table("t"), "d", nil, &zero), `SELECT * FROM "t" WHERE d <= $1`, []any{"0001-01-01 BC"}},
	} {
		var rows []map[string]any
		stmt := c.query.Find(&rows).Statement
		if stmt.SQL.String() != c.want || !reflect.DeepEqual(stmt.Vars, c.vars) {
			t.Errorf("%d: %s %#v，应为 %s %#v", i, stmt.SQL.String(), stmt.Vars, c.want, c.vars)
		}
	}
}

// 生成代码 mapper 的 jsonArrayContains：元素按 Jackson 输出（不转义 HTML 字符），四种位置；!= 为 NULL 或不包含。
func TestJSONArrayContainsIfPresent(t *testing.T) {
	text := func(value string) *string { return &value }
	var rows []map[string]any
	stmt := JSONArrayContainsIfPresent(dryRun(t).Table("t"), "tags", text(`a<"b`), false).Find(&rows).Statement
	if got := stmt.SQL.String(); got != "SELECT * FROM `t` WHERE (tags = ? OR tags LIKE ? OR tags LIKE ? OR tags LIKE ?)" {
		t.Fatal(got)
	}
	want := []any{`["a<\"b"]`, `["a<\"b",%`, `%,"a<\"b",%`, `%,"a<\"b"]`}
	for i := range want {
		if stmt.Vars[i] != want[i] {
			t.Fatalf("%v", stmt.Vars)
		}
	}
	id := int64(9007199254740993)
	stmt = JSONArrayContainsIfPresent(dryRun(t).Table("t"), "ids", &id, true).Find(&rows).Statement
	if got := stmt.SQL.String(); got != "SELECT * FROM `t` WHERE (ids IS NULL OR NOT (ids = ? OR ids LIKE ? OR ids LIKE ? OR ids LIKE ?))" ||
		stmt.Vars[0] != "[9007199254740993]" {
		t.Fatal(got, stmt.Vars)
	}
	for _, value := range []*string{nil, text("")} {
		if got := JSONArrayContainsIfPresent(dryRun(t).Table("t"), "tags", value, true).Find(&rows).Statement.SQL.String(); got != "SELECT * FROM `t`" {
			t.Fatal(got)
		}
	}
}

// JSONList：NULL 与空白读成 nil，写入保持顺序、不转义 HTML 字符。
func TestJSONList(t *testing.T) {
	var list JSONList[int64]
	if err := list.Scan([]byte("[3,1,3]")); err != nil || len(list) != 3 || list[0] != 3 || list[2] != 3 {
		t.Fatal(list, err)
	}
	for _, value := range []any{nil, "", " \n"} {
		list = JSONList[int64]{1}
		if err := list.Scan(value); err != nil || list != nil {
			t.Fatal(value, list, err)
		}
	}
	if err := list.Scan("{"); err == nil {
		t.Fatal("非 JSON 数组应报错")
	}
	value, err := JSONList[string]{"<a>", "b"}.Value()
	if err != nil || value != `["<a>","b"]` {
		t.Fatal(value, err)
	}
	if value, err := JSONList[string](nil).Value(); err != nil || value != nil {
		t.Fatal(value, err)
	}
}
