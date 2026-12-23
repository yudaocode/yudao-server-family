package permission

import (
	"context"
	"testing"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/tenant"
)

// 查重跳过空白值的口径：角色标志用 Spring hasText，菜单组件名用 Hutool isBlank。先查一次名称，不跳过时再查一次。
func TestDuplicateCheckBlank(t *testing.T) {
	count := func(check func(*Service) error) int {
		gdb, queries := dbtest.WithIDs(t), 0
		if err := gdb.Callback().Query().Before("gorm:query").Register("count", func(*gorm.DB) { queries++ }); err != nil {
			t.Fatal(err)
		}
		if err := check(&Service{db: gdb}); err != nil {
			t.Fatal(err)
		}
		return queries
	}
	for code, want := range map[string]int{"\u0085": 2, "\u001c": 1} {
		if got := count(func(s *Service) error {
			return s.validateRoleDuplicate(context.Background(), nil, tenant.Of(1), "n", code, nil)
		}); got != want {
			t.Errorf("角色标志 %q 查询 %d 次，应为 %d", code, got, want)
		}
	}
	root, name := int64(0), "n"
	for component, want := range map[string]int{"\u0085": 2, "\ufeff": 1} {
		if got := count(func(s *Service) error {
			return s.validateMenu(context.Background(), &MenuSaveVO{ParentID: &root, Name: &name, ComponentName: &component}, nil)
		}); got != want {
			t.Errorf("组件名 %q 查询 %d 次，应为 %d", component, got, want)
		}
	}
}
