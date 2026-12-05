package db

import (
	"strings"
	"testing"

	"gorm.io/driver/mysql"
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
