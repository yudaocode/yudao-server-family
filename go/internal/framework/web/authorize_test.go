package web

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/security"
)

type authorizeBody struct {
	Name *string `json:"name" validate:"notblank" msg:"notblank=名称不能为空"`
}

// 没有租户时，匿名请求不受数据权限约束，已登录的管理员按系统异常处理。
func TestDataScopeWithoutTenant(t *testing.T) {
	for name, user := range map[string]*security.LoginUser{
		"匿名":  nil,
		"管理员": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
	} {
		c, _ := gin.CreateTestContext(httptest.NewRecorder())
		c.Set(backendKey, &fakeBackend{})
		c.Set(loginUserKey, user)
		scope, err := DataScope(c)
		if user == nil && (err != nil || !scope.IsIgnore()) || user != nil && err == nil {
			t.Errorf("%s: 忽略 %v，错误 %v", name, scope.IsIgnore(), err)
		}
	}
}

// @PreAuthorize 在参数解析与校验之后判定：参数错误先返回 400，参数正确时没有权限返回 403。
func TestAuthorizeAfterBinding(t *testing.T) {
	backend := &fakeBackend{
		tokens: map[string]*security.LoginUser{
			"admin":  {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
			"tenant": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 2},
		},
		permissions: map[int64][]string{1: {"system:demo:create"}},
	}
	router := gin.New()
	router.Use(Recovery(), Authenticate(backend))
	routes := NewRouteGroup(router.Group("/admin-api"))
	routes.Handle(http.MethodPost, "/system/demo/create", RequirePermission("system:demo:create"), func(c *gin.Context) {
		req, err := Bind[authorizeBody](c)
		if err != nil {
			Fail(c, err)
			return
		}
		ts, ds, err := Scopes(c)
		if err != nil {
			Fail(c, err)
			return
		}
		Success(c, map[string]any{"name": *req.Name, "scope": ts.String(), "all": ds.Permission().All})
	})
	routes.Handle(http.MethodGet, "/system/demo/page", RequirePermission("system:demo:create"), func(c *gin.Context) {
		b := BindQuery(c)
		page := b.Page(true)
		status := b.Int("status")
		b.Long("deptId")
		if err := b.Err(); err != nil {
			Fail(c, err)
			return
		}
		if err := Authorize(c); err != nil {
			Fail(c, err)
			return
		}
		Success(c, map[string]any{"pageNo": page.PageNo, "status": status})
	})
	// 只取数据范围（不先取租户作用域）也要先判定权限
	routes.Handle(http.MethodGet, "/system/demo/scope", RequirePermission("system:demo:create"), func(c *gin.Context) {
		ds, err := DataScope(c)
		if err != nil {
			Fail(c, err)
			return
		}
		Success(c, map[string]any{"all": ds.Permission().All})
	})
	json := map[string]string{"Content-Type": "application/json"}
	with := func(token string) map[string]string {
		headers := map[string]string{"Authorization": "Bearer " + token}
		for k, v := range json {
			headers[k] = v
		}
		return headers
	}
	cases := []struct {
		name, method, path string
		headers            map[string]string
		body, want         string
	}{
		{"无权限且参数错误先报参数", "POST", "/admin-api/system/demo/create", with("tenant"), `{}`, `{"code":400,"data":null,"msg":"请求参数不正确:名称不能为空"}`},
		{"无权限参数正确报 403", "POST", "/admin-api/system/demo/create", with("tenant"), `{"name":"a"}`, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"有权限", "POST", "/admin-api/system/demo/create", with("admin"), `{"name":"a"}`, `{"code":0,"data":{"all":true,"name":"a","scope":"tenant(1)"},"msg":""}`},
		{"未登录仍先 401", "POST", "/admin-api/system/demo/create", json, `{}`, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"多个转换错误取参数名最小的", "GET", "/admin-api/system/demo/page?status=x&deptId=y&pageNo=0", with("tenant"), "",
			`{"code":400,"data":null,"msg":"请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Long' for property 'deptId'; For input string: \"y\""}`},
		{"没有转换错误才校验分页", "GET", "/admin-api/system/demo/page?status=1&pageNo=0", with("tenant"), "", `{"code":400,"data":null,"msg":"请求参数不正确:页码最小值为 1"}`},
		{"查询参数正确后判定权限", "GET", "/admin-api/system/demo/page?status=1", with("tenant"), "", `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"单独取数据范围也判定权限", "GET", "/admin-api/system/demo/scope", with("tenant"), "", `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"单独取数据范围有权限", "GET", "/admin-api/system/demo/scope", with("admin"), "", `{"code":0,"data":{"all":true},"msg":""}`},
	}
	for _, c := range cases {
		recorder := serveBody(router, c.method, c.path, c.headers, c.body)
		if got := recorder.Body.String(); got != c.want {
			t.Errorf("%s: got %s\nwant %s", c.name, got, c.want)
		}
	}
}
