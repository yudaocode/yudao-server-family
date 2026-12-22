package user

import (
	"context"
	"errors"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
)

// AdminUserMapper#selectByUsername 等是 selectOne：一行时按编号判断重复，多行时按系统异常。
func TestValidateUniqueRejectsDuplicateRows(t *testing.T) {
	name, self := "admin", int64(1)
	check := func(id *int64, ids ...int64) error {
		gdb := dbtest.WithIDs(t, ids...)
		return (&Service{db: gdb}).validateUnique(context.Background(), gdb, tenant.Of(1), validateIgnore, id, "username", &name,
			enums.UserUsernameExists)
	}
	if err := check(&self, 1, 2); !errors.Is(err, db.ErrTooManyResults) {
		t.Errorf("多行应按系统异常，得到 %v", err)
	}
	if err := check(&self, 1); err != nil {
		t.Errorf("只有自己一行时应通过，得到 %v", err)
	}
	var service *exception.ServiceError
	if err := check(nil, 2); !errors.As(err, &service) || service.Code != enums.UserUsernameExists.Code {
		t.Errorf("另有一行时应报用户名已存在，得到 %v", err)
	}
}
