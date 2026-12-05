package web

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/security"
)

func init() {
	gin.SetMode(gin.TestMode)
}

func TestLongAndTimeJSON(t *testing.T) {
	type payload struct {
		Small  Long  `json:"small"`
		Edge   Long  `json:"edge"`
		Negate Long  `json:"negate"`
		Inside Long  `json:"inside"`
		Null   *Long `json:"null"`
		At     Time  `json:"at"`
		HTML   string
	}
	body, err := Marshal(payload{
		Small: 1, Edge: 9007199254740991, Negate: -9007199254740991, Inside: 9007199254740990,
		At: Time(time.Date(2026, 1, 2, 3, 4, 5, 6_000_000, time.UTC)), HTML: "<a&b>",
	})
	want := `{"small":1,"edge":"9007199254740991","negate":"-9007199254740991","inside":9007199254740990,` +
		`"null":null,"at":1767323045006,"HTML":"<a&b>"}`
	if err != nil || string(body) != want {
		t.Fatalf("Marshal = %s, %v", body, err)
	}
}

func TestExceptionFormat(t *testing.T) {
	code := exception.ErrorCode{Code: 1002000004, Msg: "验证码不正确，原因：{}"}
	if got := exception.New(code, "验证失败").Msg; got != "验证码不正确，原因：验证失败" {
		t.Fatalf("New = %s", got)
	}
	if got := exception.New(code).Msg; got != "验证码不正确，原因：{}" {
		t.Fatalf("无参数时原样保留: %s", got)
	}
}

type bindTarget struct {
	Name    string `json:"name" validate:"required,max=4" msg:"required=名字不能为空;max=名字过长"`
	Age     *int32 `json:"age" validate:"required" msg:"required=年龄不能为空"`
	Enabled *bool  `json:"enabled"`
	ID      *int64 `json:"id"`
}

func bind(t *testing.T, contentType, body string) (*bindTarget, error) {
	t.Helper()
	recorder := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(recorder)
	c.Request = httptest.NewRequest(http.MethodPost, "/x", strings.NewReader(body))
	if contentType != "" {
		c.Request.Header.Set("Content-Type", contentType)
	}
	var target bindTarget
	err := BindJSON(c, &target)
	return &target, err
}

func serviceMessage(err error) string {
	var service *exception.ServiceError
	if errors.As(err, &service) {
		return service.Msg
	}
	return ""
}

func TestBindJSONCoercionAndMessages(t *testing.T) {
	target, err := bind(t, "application/json;charset=UTF-8", `{"name":12,"age":"30","enabled":"true","id":1.9,"unknown":[1]}`)
	if err != nil || target.Name != "12" || *target.Age != 30 || !*target.Enabled || *target.ID != 1 {
		t.Fatalf("宽松转换失败: %+v %v", target, err)
	}
	target, err = bind(t, "application/json", `{"name":"a","age":"","enabled":""}`)
	if serviceMessage(err) != "请求参数不正确:年龄不能为空" || target.Enabled != nil {
		t.Fatalf("空串应转 null: %v", err)
	}
	cases := []struct {
		contentType, body, message string
	}{
		{"text/plain", `{}`, "请求类型不正确:Content-Type 'text/plain' is not supported"},
		{"", `{}`, "请求类型不正确:Content-Type 'application/octet-stream' is not supported"},
		{"application/json", ``, "请求参数类型错误: request body 缺失"},
		{"application/json", `null`, "请求参数类型错误: request body 缺失"},
		{"application/json", `[]`, "请求参数类型错误"},
		{"application/json", `{"name":{}}`, "请求参数类型错误:name"},
		{"application/json", `{"age":"abc"}`, "请求参数类型错误:abc"},
		{"application/json", `{"age":true}`, "请求参数类型错误:age"},
		{"application/json", `{"age":2147483648}`, "请求参数类型错误:age"},
		{"application/json", `{"enabled":"yes"}`, "请求参数类型错误:yes"},
		{"application/json", `{"age":1}`, "请求参数不正确:名字不能为空"},
		{"application/json", `{"name":"abcde"}`, "请求参数不正确:名字过长"},
		{"application/vnd.api+json", `{"name":"a"}`, "请求参数不正确:年龄不能为空"},
	}
	for _, c := range cases {
		if _, err := bind(t, c.contentType, c.body); serviceMessage(err) != c.message {
			t.Errorf("%s %s: 得到 %v，期望 %s", c.contentType, c.body, err, c.message)
		}
	}
	if _, err := bind(t, "application/json", `{"name":`); err == nil || serviceMessage(err) != "" {
		t.Fatalf("JSON 语法错误应按系统异常: %v", err)
	}
}

type fakeBackend struct {
	tokens      map[string]*security.LoginUser
	permissions map[int64][]string
	invalid     map[int64]error
	failToken   bool
}

func (b *fakeBackend) CheckAccessToken(_ context.Context, token string) (*security.LoginUser, error) {
	if b.failToken {
		return nil, errors.New("数据库不可用")
	}
	if user, ok := b.tokens[token]; ok {
		copied := *user
		return &copied, nil
	}
	return nil, exception.Of(401, "访问令牌不存在")
}

func (b *fakeBackend) HasAnyPermissions(_ context.Context, user *security.LoginUser, tenantID int64, permissions ...string) (bool, error) {
	if tenantID != user.TenantID {
		return false, nil
	}
	for _, owned := range b.permissions[user.ID] {
		for _, permission := range permissions {
			if owned == permission {
				return true, nil
			}
		}
	}
	return false, nil
}

func (b *fakeBackend) ValidTenant(_ context.Context, tenantID int64) error {
	return b.invalid[tenantID]
}

func newTestRouter(backend *fakeBackend) *gin.Engine {
	router := gin.New()
	router.HandleMethodNotAllowed = true
	router.Use(Recovery(), CORS(), Authenticate(backend))
	router.NoRoute(NoRoute)
	router.NoMethod(NoMethod)
	routes := NewRouteGroup(router.Group("/admin-api"))
	echo := func(c *gin.Context) {
		scope, err := TenantScope(c)
		if err != nil {
			Fail(c, err)
			return
		}
		visiting := false
		if user := LoginUser(c); user != nil {
			visiting = user.IsVisiting()
		}
		Success(c, map[string]any{"scope": scope.String(), "visiting": visiting})
	}
	routes.Handle(http.MethodGet, "/system/open", PermitAll, echo)
	routes.Handle(http.MethodGet, "/system/ignore", PermitAllTenantIgnore, echo)
	routes.Handle(http.MethodGet, "/system/mine", Authenticated, echo)
	routes.Handle(http.MethodGet, "/system/auth/mine", Authenticated, echo)
	routes.Handle(http.MethodGet, "/system/guarded", RequirePermission("system:user:query"), echo)
	routes.Handle(http.MethodGet, "/system/panic", PermitAllTenantIgnore, func(*gin.Context) { panic("boom") })
	return router
}

func serve(router *gin.Engine, method, path string, headers map[string]string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, path, nil)
	for name, value := range headers {
		request.Header.Set(name, value)
	}
	recorder := httptest.NewRecorder()
	router.ServeHTTP(recorder, request)
	return recorder
}

func TestGuardOrder(t *testing.T) {
	backend := &fakeBackend{
		tokens: map[string]*security.LoginUser{
			"admin":  {ID: 1, UserType: security.UserTypeAdmin, TenantID: 1},
			"tenant": {ID: 2, UserType: security.UserTypeAdmin, TenantID: 2},
			"member": {ID: 3, UserType: security.UserTypeMember, TenantID: 1},
		},
		permissions: map[int64][]string{1: {"system:user:query", security.VisitTenantPermission}},
		invalid:     map[int64]error{9: exception.Of(1002015002, "名字为【过期】的租户已过期")},
	}
	router := newTestRouter(backend)
	cases := []struct {
		name, method, path string
		headers            map[string]string
		body               string
	}{
		{"匿名访问受保护接口", "GET", "/admin-api/system/mine", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"无效令牌按匿名", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer bad", "tenant-id": "1"}, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"免登录缺租户", "GET", "/admin-api/system/open", nil, `{"code":400,"data":null,"msg":"请求的租户标识未传递，请进行排查"}`},
		{"免登录租户无效", "GET", "/admin-api/system/open", map[string]string{"tenant-id": "9"}, `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`},
		{"非数字租户头按未传", "GET", "/admin-api/system/open", map[string]string{"tenant-id": "x"}, `{"code":400,"data":null,"msg":"请求的租户标识未传递，请进行排查"}`},
		{"忽略租户", "GET", "/admin-api/system/ignore", nil, `{"code":0,"data":{"scope":"ignore(@TenantIgnore 接口)","visiting":false},"msg":""}`},
		{"登录后默认用户租户", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"令牌查询参数", "GET", "/admin-api/system/mine?token=admin", nil, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"跨租户", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin", "tenant-id": "2"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"跨租户先于租户校验", "GET", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer admin", "tenant-id": "9"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"会员令牌", "GET", "/admin-api/system/open", map[string]string{"Authorization": "Bearer member", "tenant-id": "1"}, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"缺权限", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer tenant"}, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"有权限", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"切换租户无权限", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":403,"data":null,"msg":"您无权切换租户"}`},
		{"切换租户跳过权限码", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer admin", "visit-tenant-id": "2"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":true},"msg":""}`},
		{"切换与当前相同", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "2"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":false},"msg":""}`},
		{"认证路径不切换", "GET", "/admin-api/system/auth/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":false},"msg":""}`},
		{"未匹配匿名", "GET", "/admin-api/none", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"未匹配已登录", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer admin"}, `{"code":404,"data":null,"msg":"请求地址不存在:admin-api/none"}`},
		{"方法不匹配", "POST", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin"}, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'POST' is not supported"}`},
		{"panic", "GET", "/admin-api/system/panic", nil, `{"code":500,"data":null,"msg":"系统异常"}`},
	}
	for _, c := range cases {
		recorder := serve(router, c.method, c.path, c.headers)
		if recorder.Code != http.StatusOK || recorder.Body.String() != c.body {
			t.Errorf("%s: HTTP %d %s", c.name, recorder.Code, recorder.Body.String())
		}
	}
	backend.failToken = true
	if recorder := serve(router, "GET", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer admin"}); recorder.Body.String() != `{"code":500,"data":null,"msg":"系统异常"}` {
		t.Fatalf("令牌校验故障应为系统异常: %s", recorder.Body.String())
	}
}

func TestCORS(t *testing.T) {
	router := newTestRouter(&fakeBackend{})
	preflight := serve(router, http.MethodOptions, "/admin-api/system/auth/login", map[string]string{
		"Origin": "http://localhost:5666", "Access-Control-Request-Method": "POST",
		"Access-Control-Request-Headers": "content-type, tenant-id",
	})
	header := preflight.Header()
	if preflight.Code != 200 || preflight.Body.Len() != 0 ||
		header.Get("Access-Control-Allow-Origin") != "http://localhost:5666" ||
		header.Get("Access-Control-Allow-Methods") != "POST" ||
		header.Get("Access-Control-Allow-Headers") != "content-type,tenant-id" ||
		header.Get("Access-Control-Allow-Credentials") != "true" || header.Get("Access-Control-Max-Age") != "" ||
		strings.Join(header.Values("Vary"), ",") != "Origin,Access-Control-Request-Method,Access-Control-Request-Headers" {
		t.Fatalf("预检响应不正确: %d %v %q", preflight.Code, header, preflight.Body.String())
	}
	actual := serve(router, http.MethodGet, "/admin-api/system/ignore", map[string]string{"Origin": "http://localhost:5666"})
	if actual.Header().Get("Access-Control-Allow-Origin") != "http://localhost:5666" || actual.Header().Get("Access-Control-Allow-Methods") != "" {
		t.Fatalf("实际请求的跨域头不正确: %v", actual.Header())
	}
	same := serve(router, http.MethodGet, "/admin-api/system/ignore", map[string]string{"Origin": "http://example.com"})
	if same.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("同源请求不应带跨域头")
	}
}

func TestObtainAuthorizationAndClientIP(t *testing.T) {
	for _, c := range [][3]string{
		{"Bearer abc ", "", "abc"}, {"", "q", "q"}, {"  ", "q", ""}, {"raw", "", "raw"}, {"x Bearer y", "", "y"},
	} {
		if got := security.ObtainAuthorization(c[0], c[1]); got != c[2] {
			t.Errorf("ObtainAuthorization(%q, %q) = %q", c[0], c[1], got)
		}
	}
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest(http.MethodGet, "/", nil)
	c.Request.RemoteAddr = "[::1]:5000"
	if ClientIP(c) != "::1" {
		t.Fatalf("连接地址: %s", ClientIP(c))
	}
	c.Request.Header.Set("X-Forwarded-For", "unknown, 10.0.0.1")
	if ClientIP(c) != "10.0.0.1" {
		t.Fatalf("代理头: %s", ClientIP(c))
	}
}
