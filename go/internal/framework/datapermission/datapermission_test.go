package datapermission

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

func sqlOf(t *testing.T, scope Scope, users bool) string {
	gdb := dryRun(t)
	var rows []map[string]any
	query := gdb.Table("system_users")
	if users {
		query = scope.Users(query, "system_users")
	} else {
		query = scope.Dept(query, "system_users")
	}
	stmt := query.Find(&rows).Statement
	return gdb.Dialector.Explain(stmt.SQL.String(), stmt.Vars...)
}

func TestScopeConditions(t *testing.T) {
	cases := []struct {
		name  string
		scope Scope
		users bool
		want  string
	}{
		{"全部", Of(9, DeptDataPermission{All: true}), true, "SELECT * FROM `system_users`"},
		{"忽略", Ignore("测试"), true, "SELECT * FROM `system_users`"},
		{"部门与本人", Of(9, DeptDataPermission{Self: true, DeptIDs: []int64{1, 2}}), true,
			"WHERE (system_users.dept_id IN (1,2) OR system_users.id = 9)"},
		{"仅部门", Of(9, DeptDataPermission{DeptIDs: []int64{3}}), true, "WHERE system_users.dept_id IN (3)"},
		{"仅本人", Of(9, DeptDataPermission{Self: true}), true, "WHERE system_users.id = 9"},
		{"什么都没有", Of(9, DeptDataPermission{}), true, "WHERE 1 = 0"},
		{"部门表只有本人时恒假", Of(9, DeptDataPermission{Self: true}), false, "WHERE 1 = 0"},
	}
	for _, c := range cases {
		if got := sqlOf(t, c.scope, c.users); !strings.Contains(got, c.want) {
			t.Errorf("%s: %s 不含 %s", c.name, got, c.want)
		}
	}
	if !Of(1, DeptDataPermission{DeptIDs: []int64{5}}).AllowsDept(5) || Of(1, DeptDataPermission{DeptIDs: []int64{5}}).AllowsDept(6) {
		t.Error("AllowsDept 判定不对")
	}
	if !Ignore("x").AllowsDept(6) || !Of(1, DeptDataPermission{All: true}).AllowsDept(6) {
		t.Error("忽略与全部应允许任意部门")
	}
}
