package user

import (
	"context"
	"errors"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/post"
)

// 修改用户不带编号：先查重；昵称、头像任一非 null 时按系统异常；都没有时成功且不写库（假库不支持写入）。
func TestUpdateUserWithoutID(t *testing.T) {
	text := "nobody"
	update := func(req UserSaveReqVO, ids ...int64) error {
		gdb := dbtest.WithIDs(t, ids...)
		req.Username = &text
		service := &Service{db: gdb, deps: Deps{Posts: post.NewService(gdb)}}
		return service.UpdateUser(context.Background(), operatelog.Request{}, tenant.Of(1), validateIgnore, &req)
	}
	if err := update(UserSaveReqVO{}); err != nil {
		t.Errorf("没有昵称、头像、岗位时应成功，得到 %v", err)
	}
	if err := update(UserSaveReqVO{Nickname: &text}); !errors.Is(err, errUserIDNull) {
		t.Errorf("带昵称应按系统异常，得到 %v", err)
	}
	if err := update(UserSaveReqVO{Avatar: &text}); !errors.Is(err, errUserIDNull) {
		t.Errorf("带头像应按系统异常，得到 %v", err)
	}
	var service *exception.ServiceError
	if err := update(UserSaveReqVO{Nickname: &text}, 1); !errors.As(err, &service) || service.Code != enums.UserUsernameExists.Code {
		t.Errorf("用户名已占用应先报已存在，得到 %v", err)
	}
}

// 唯一性校验按 StrUtil.isBlank 跳过空白：U+FEFF 算空白，U+0085 不算。
func TestValidateUniqueBlank(t *testing.T) {
	for value, skipped := range map[string]bool{"\ufeff": true, "\u0085": false} {
		gdb := dbtest.WithIDs(t, 1)
		err := (&Service{db: gdb}).validateUnique(context.Background(), gdb, tenant.Of(1), validateIgnore, nil, "mobile", &value,
			enums.UserMobileExists)
		if (err == nil) != skipped {
			t.Errorf("%q 跳过应为 %v，得到 %v", value, skipped, err)
		}
	}
}
