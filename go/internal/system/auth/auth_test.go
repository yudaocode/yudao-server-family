package auth

import (
	"errors"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

func TestBuildMenuTree(t *testing.T) {
	path := "/system"
	menus := []model.Menu{
		{ID: 3, ParentID: 1, Name: "用户", Type: enums.MenuTypeMenu, Sort: 2, Visible: true},
		{ID: 1, ParentID: 0, Name: "系统", Type: enums.MenuTypeDir, Sort: 1, Path: &path, AlwaysShow: true},
		{ID: 4, ParentID: 1, Name: "角色", Type: enums.MenuTypeMenu, Sort: 1, KeepAlive: true},
		{ID: 5, ParentID: 3, Name: "查询", Type: enums.MenuTypeButton, Sort: 1},
		{ID: 6, ParentID: 99, Name: "孤儿", Type: enums.MenuTypeMenu, Sort: 1},
		{ID: 7, ParentID: 0, Name: "首页", Type: enums.MenuTypeMenu, Sort: 0},
	}
	body, err := web.Marshal(buildMenuTree(menus))
	want := `[{"id":7,"parentId":0,"name":"首页","path":null,"component":null,"componentName":null,"icon":null,"visible":false,"keepAlive":false,"alwaysShow":false,"children":null},` +
		`{"id":1,"parentId":0,"name":"系统","path":"/system","component":null,"componentName":null,"icon":null,"visible":false,"keepAlive":false,"alwaysShow":true,"children":[` +
		`{"id":4,"parentId":1,"name":"角色","path":null,"component":null,"componentName":null,"icon":null,"visible":false,"keepAlive":true,"alwaysShow":false,"children":null},` +
		`{"id":3,"parentId":1,"name":"用户","path":null,"component":null,"componentName":null,"icon":null,"visible":true,"keepAlive":false,"alwaysShow":false,"children":null}]}]`
	if err != nil || string(body) != want {
		t.Fatalf("buildMenuTree = %s", body)
	}
	if body, _ := web.Marshal(buildMenuTree(nil)); string(body) != "[]" {
		t.Fatalf("空菜单应输出 []，得到 %s", body)
	}
}

func message(err error) string {
	var service *exception.ServiceError
	if errors.As(err, &service) {
		return service.Msg
	}
	return ""
}

func TestLoginRequestValidation(t *testing.T) {
	code, state := "c", ""
	social := int32(10)
	invalid := int32(11)
	cases := []struct {
		request AuthLoginReqVO
		message string
	}{
		{AuthLoginReqVO{Password: "admin123"}, "请求参数不正确:登录账号不能为空"},
		{AuthLoginReqVO{Username: "ad", Password: "admin123"}, "请求参数不正确:账号长度为 4-30 位"},
		{AuthLoginReqVO{Username: "adm!n", Password: "admin123"}, "请求参数不正确:账号格式为数字以及字母"},
		{AuthLoginReqVO{Username: "admin"}, "请求参数不正确:密码不能为空"},
		{AuthLoginReqVO{Username: "admin", Password: "12345678901234567"}, "请求参数不正确:密码长度为 4-16 位"},
		{AuthLoginReqVO{Username: "admin", Password: "admin123", SocialType: &invalid}, "请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"},
		{AuthLoginReqVO{Username: "admin", Password: "admin123", SocialType: &social}, "请求参数不正确:授权码不能为空"},
		{AuthLoginReqVO{Username: "admin", Password: "admin123", SocialType: &social, SocialCode: &code, SocialState: &state}, "请求参数不正确:授权 state 不能为空"},
		{AuthLoginReqVO{Username: "admin", Password: "admin123"}, ""},
	}
	for _, c := range cases {
		if got := message(web.Validate(&c.request)); got != c.message {
			t.Errorf("%+v: 得到 %q，期望 %q", c.request, got, c.message)
		}
	}
}
