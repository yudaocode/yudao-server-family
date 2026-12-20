package web

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"sync"
	"testing"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/security"
)

type memoryLogs struct {
	mu     sync.Mutex
	access []apilog.AccessLog
	errors []apilog.ErrorLog
}

func (m *memoryLogs) CreateAccessLog(_ context.Context, log apilog.AccessLog) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.access = append(m.access, log)
	return nil
}

func (m *memoryLogs) CreateErrorLog(_ context.Context, log apilog.ErrorLog) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.errors = append(m.errors, log)
	return nil
}

// apiLogRouter 与 app.newRouter 相同的中间件顺序；路由用 Java 里真实存在的路径，以便查到模块与操作名。
func apiLogRouter(backend *fakeBackend, dispatcher *apilog.Dispatcher) *gin.Engine {
	router := gin.New()
	router.HandleMethodNotAllowed = true
	router.RedirectTrailingSlash = false
	router.RedirectFixedPath = false
	router.Use(Recovery(), CORS(), APILog(APILogConfig{Dispatcher: dispatcher, AccessLogEnable: true}), Recovery(), Authenticate(backend))
	routes := NewRouteGroup(router.Group("/admin-api"))
	router.NoRoute(routes.NoRoute)
	router.NoMethod(routes.NoMethod)
	ok := func(c *gin.Context) {
		if _, err := TenantScope(c); err != nil {
			Fail(c, err)
			return
		}
		Success(c, true)
	}
	bindAndFail := func(c *gin.Context) {
		var body struct {
			Name *string `json:"name"`
		}
		if err := BindJSON(c, &body); err != nil {
			Fail(c, err)
			return
		}
		Fail(c, errors.New("数据库不可用"))
	}
	routes.Handle(http.MethodGet, "/system/auth/get-permission-info", Authenticated, ok)
	routes.Handle(http.MethodGet, "/system/notify-message/get-unread-count", Authenticated, ok)
	routes.Handle(http.MethodPost, "/system/oauth2/token", PermitAll, ok)
	routes.Handle(http.MethodPost, "/system/auth/create-qrcode", PermitAll, bindAndFail)
	routes.Handle(http.MethodGet, "/system/user/page", RequirePermission("system:user:query"), ok)
	routes.Handle(http.MethodPut, "/system/user/update", Authenticated, bindAndFail)
	routes.Handle(http.MethodGet, "/system/tenant/simple-list", PermitAllTenantIgnore, func(*gin.Context) { panic("boom") })
	routes.Handle(http.MethodGet, "/system/user/export-excel", Authenticated, func(c *gin.Context) {
		c.Data(http.StatusOK, "application/octet-stream", []byte("x"))
	})
	routes.Handle(http.MethodPost, "/infra/config/create", Authenticated, ok)
	routes.Handle(http.MethodPost, "/infra/file/create", Authenticated, ok)
	return router
}

func apiLogBackend() *fakeBackend {
	return &fakeBackend{
		tokens: map[string]*security.LoginUser{
			"admin": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
			"plain": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 1},
		},
		permissions: map[int64][]string{1: {"system:user:query", security.VisitTenantPermission}},
	}
}

func collectLogs(t *testing.T, run func(router *gin.Engine)) *memoryLogs {
	t.Helper()
	logs := &memoryLogs{}
	dispatcher := apilog.NewDispatcher(logs)
	run(apiLogRouter(apiLogBackend(), dispatcher))
	dispatcher.Close(context.Background())
	return logs
}

func strOf(p *string) string {
	if p == nil {
		return "<nil>"
	}
	return *p
}

// TestAccessLogResultCodes 经统一响应写出的结果记真实结果码；过滤器直接写出的 401、403、租户错误记 0 与空串，且没有处理器信息。
func TestAccessLogResultCodes(t *testing.T) {
	admin := map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}
	cases := []struct {
		name, method, path string
		headers            map[string]string
		code               int
		msg                string
		module, opName     string
		operateType        string
	}{
		{"成功", "GET", "/admin-api/system/auth/get-permission-info", admin, 0, "", "管理后台 - 认证", "获取登录用户的权限信息", "1"},
		{"未登录 401 在过滤器", "GET", "/admin-api/system/auth/get-permission-info", map[string]string{"tenant-id": "1"}, 0, "", "<nil>", "<nil>", "<nil>"},
		{"越权租户 403 在过滤器", "GET", "/admin-api/system/auth/get-permission-info", map[string]string{"Authorization": "Bearer admin", "tenant-id": "9"}, 0, "", "<nil>", "<nil>", "<nil>"},
		{"缺权限 403 在处理器", "GET", "/admin-api/system/user/page", map[string]string{"Authorization": "Bearer plain", "tenant-id": "1"}, 403, "没有该操作权限", "管理后台 - 用户", "获得用户分页列表", "1"},
		{"切换租户无权限 403 在拦截器", "GET", "/admin-api/system/user/page", map[string]string{"Authorization": "Bearer plain", "tenant-id": "1", "visit-tenant-id": "3"}, 403, "您无权切换租户", "管理后台 - 用户", "获得用户分页列表", "1"},
		{"404", "GET", "/admin-api/system/none", admin, 404, "请求地址不存在:admin-api/system/none", "<nil>", "<nil>", "<nil>"},
		{"405", "DELETE", "/admin-api/system/user/page", admin, 405, "请求方法不正确:Request method 'DELETE' is not supported", "<nil>", "<nil>", "<nil>"},
		{"导出不经 CommonResult", "GET", "/admin-api/system/user/export-excel", admin, 0, "", "管理后台 - 用户", "导出用户", "5"},
		{"panic 按系统异常", "GET", "/admin-api/system/tenant/simple-list", nil, 500, "系统异常", "管理后台 - 租户", "获取租户精简信息列表", "1"},
		{"HEAD 按 GET 处理器、操作类型 OTHER", "HEAD", "/admin-api/system/user/page", admin, 0, "", "管理后台 - 用户", "获得用户分页列表", "0"},
		{"HEAD 免登录接口未登录 401 在过滤器", "HEAD", "/admin-api/system/tenant/simple-list", nil, 0, "", "<nil>", "<nil>", "<nil>"},
	}
	for _, item := range cases {
		logs := collectLogs(t, func(router *gin.Engine) { serve(router, item.method, item.path, item.headers) })
		if len(logs.access) != 1 {
			t.Fatalf("%s: 访问日志 %d 条", item.name, len(logs.access))
		}
		log := logs.access[0]
		operateType := "<nil>"
		if log.OperateType != nil {
			operateType = string(rune('0' + *log.OperateType))
		}
		if log.ResultCode != item.code || log.ResultMsg != item.msg || strOf(log.OperateModule) != item.module ||
			strOf(log.OperateName) != item.opName || operateType != item.operateType {
			t.Errorf("%s: %d %q %s %s %s", item.name, log.ResultCode, log.ResultMsg, strOf(log.OperateModule), strOf(log.OperateName), operateType)
		}
		if log.ApplicationName != "yudao-server" || log.RequestURL != item.path || log.RequestMethod != item.method {
			t.Errorf("%s: %+v", item.name, log)
		}
	}
}

// TestAccessLogUserAndTenant 匿名用户编号 0、类型按前缀；忽略租户的路由按请求的租户写（带 tenant-id 记该租户，登录未带
// 记用户的租户，都没有记 0）；切换租户时访问日志记用户自己的租户、错误日志记访问的租户。
func TestAccessLogUserAndTenant(t *testing.T) {
	logs := collectLogs(t, func(router *gin.Engine) {
		serve(router, "GET", "/admin-api/system/tenant/simple-list", map[string]string{"tenant-id": "5"})
		serveBody(router, "PUT", "/admin-api/system/user/update", map[string]string{
			"Authorization": "Bearer admin", "tenant-id": "1", "visit-tenant-id": "7", "Content-Type": "application/json",
		}, `{"name":"x"}`)
	})
	if len(logs.access) != 2 || len(logs.errors) != 2 {
		t.Fatalf("访问日志 %d 条，错误日志 %d 条", len(logs.access), len(logs.errors))
	}
	byURL := map[string]apilog.AccessLog{}
	for _, log := range logs.access {
		byURL[log.RequestURL] = log
	}
	anonymous := byURL["/admin-api/system/tenant/simple-list"]
	if anonymous.UserID != 0 || anonymous.UserType != enums.UserTypeAdmin || anonymous.TenantID != 5 {
		t.Errorf("忽略租户、带 tenant-id 的匿名请求: %+v", anonymous)
	}
	for _, item := range []struct {
		name    string
		headers map[string]string
		tenant  int64
	}{
		{"忽略租户、匿名、没有 tenant-id", nil, 0},
		{"忽略租户、登录、没有 tenant-id", map[string]string{"Authorization": "Bearer admin"}, 1},
	} {
		got := collectLogs(t, func(router *gin.Engine) {
			serve(router, "GET", "/admin-api/system/tenant/simple-list", item.headers)
		})
		if len(got.access) != 1 || len(got.errors) != 1 || got.access[0].TenantID != item.tenant || got.errors[0].TenantID != item.tenant {
			t.Errorf("%s: 访问日志 %+v 错误日志 %+v", item.name, got.access, got.errors)
		}
	}
	visited := byURL["/admin-api/system/user/update"]
	if visited.UserID != 1 || visited.TenantID != 1 || visited.ResultCode != 500 {
		t.Errorf("切换租户: %+v", visited)
	}
	for _, log := range logs.errors {
		switch log.RequestURL {
		case "/admin-api/system/tenant/simple-list":
			if log.TenantID != 5 || log.Operator != nil || log.ExceptionName != "string" || log.ExceptionMessage != "string: boom" {
				t.Errorf("panic 错误日志: %+v", log)
			}
		case "/admin-api/system/user/update":
			if log.TenantID != 7 || log.Operator == nil || *log.Operator != 1 || log.ExceptionName != "*errors.errorString" ||
				log.ExceptionMessage != "errorString: 数据库不可用" || log.ExceptionRootCauseMessage != "errorString: 数据库不可用" {
				t.Errorf("系统异常错误日志: %+v", log)
			}
			if !strings.HasSuffix(log.ExceptionClassName, "framework/web") || log.ExceptionFileName != "apilog_test.go" || log.ExceptionLineNumber == 0 {
				t.Errorf("异常位置: %s %s %s %d", log.ExceptionClassName, log.ExceptionMethodName, log.ExceptionFileName, log.ExceptionLineNumber)
			}
			if log.RequestParams != `{"query":{},"body":"{\"name\":\"x\"}"}` {
				t.Errorf("错误日志参数: %s", log.RequestParams)
			}
		}
	}
}

// TestAccessLogRequestParamsAndAnnotations 请求参数（查询串、表单、JSON 体）的脱敏；enable=false 不记；
// requestEnable=false 不记参数但错误日志照记；sanitizeKeys 额外删除。处理器仍能读到完整的 JSON 体。
func TestAccessLogRequestParamsAndAnnotations(t *testing.T) {
	var seenBody string
	logs := collectLogs(t, func(router *gin.Engine) {
		router.POST("/admin-api/echo-body", func(c *gin.Context) {
			body, _ := io.ReadAll(c.Request.Body)
			seenBody = string(body)
			Success(c, true)
		})
		serveBody(router, "POST", "/admin-api/echo-body?pageNo=1&name=x&token=t", map[string]string{"Content-Type": "Application/JSON;charset=UTF-8"},
			`{"password":"p","keep":{"accessToken":1,"v":[1.0,1e7]}}`)
		serve(router, "GET", "/admin-api/system/notify-message/get-unread-count", map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"})
		serveBody(router, "POST", "/admin-api/system/oauth2/token", map[string]string{"tenant-id": "1", "Content-Type": "application/x-www-form-urlencoded"},
			"grant_type=authorization_code&code=abc&redirect_uri=u&client_secret=s")
		serveBody(router, "POST", "/admin-api/system/auth/create-qrcode", map[string]string{"tenant-id": "1", "Content-Type": "application/json"},
			`{"secret":"s","name":"n"}`)
	})
	if seenBody != `{"password":"p","keep":{"accessToken":1,"v":[1.0,1e7]}}` {
		t.Errorf("处理器读到的请求体: %q", seenBody)
	}
	params := map[string]string{}
	for _, log := range logs.access {
		params[log.RequestURL] = strOf(log.RequestParams)
	}
	want := map[string]string{
		"/admin-api/echo-body":                 `{"query":"{\"pageNo\":\"1\",\"name\":\"x\"}","body":"{\"keep\":{\"v\":[1.0,1.0E7]}}"}`,
		"/admin-api/system/oauth2/token":       `{"query":"{\"grant_type\":\"authorization_code\",\"redirect_uri\":\"u\"}","body":null}`,
		"/admin-api/system/auth/create-qrcode": "<nil>",
	}
	if len(logs.access) != 3 {
		t.Fatalf("访问日志 %d 条（get-unread-count 不应记录）: %v", len(logs.access), params)
	}
	for url, expected := range want {
		if params[url] != expected {
			t.Errorf("%s:\n got %s\nwant %s", url, params[url], expected)
		}
	}
	if len(logs.errors) != 1 || logs.errors[0].RequestParams != `{"query":{},"body":"{\"name\":\"n\"}"}` {
		t.Errorf("requestEnable=false 的错误日志: %+v", logs.errors)
	}
}

// TestFamilySanitizeKeysOnFilterExit 参数配置写入的 value、文件登记的 url 在过滤器提前结束（未登录 401、越权租户
// 403、认证时系统异常）与没有匹配到路由（Go 没有登记的 App 文件登记、405、结尾多 `/` 的 404）时同样不进访问日志与
// 错误日志；这些请求仍然没有模块、操作名与操作类型（与 Java 一致）。
func TestFamilySanitizeKeysOnFilterExit(t *testing.T) {
	const config = `{"key":"k","value":"secret-value","visible":false}`
	const file = `{"path":"a.txt","url":"https://u:p@example.invalid/a.txt?sig=secret-url"}`
	json := map[string]string{"Content-Type": "application/json"}
	with := func(extra map[string]string) map[string]string {
		merged := map[string]string{}
		for _, source := range []map[string]string{json, extra} {
			for name, value := range source {
				merged[name] = value
			}
		}
		return merged
	}
	logs := collectLogs(t, func(router *gin.Engine) {
		serveBody(router, "POST", "/admin-api/infra/config/create", with(map[string]string{"tenant-id": "1"}), config)
		serveBody(router, "POST", "/admin-api/infra/config/create", with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "9"}), config)
		serveBody(router, "POST", "/admin-api/infra/file/create", with(map[string]string{"tenant-id": "1"}), file)
		serveBody(router, "POST", "/admin-api/infra/config/create", with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}), config)
		serveBody(router, "POST", "/app-api/infra/file/create", with(map[string]string{"tenant-id": "1"}), file)
		serveBody(router, "POST", "/app-api/infra/file/create", with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}), file)
		serveBody(router, "PUT", "/admin-api/infra/config/create", with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}), config)
		serveBody(router, "POST", "/admin-api/infra/config/create/", with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}), config)
	})
	failing := &memoryLogs{}
	dispatcher := apilog.NewDispatcher(failing)
	backend := apiLogBackend()
	backend.failToken = true
	serveBody(apiLogRouter(backend, dispatcher), "POST", "/admin-api/infra/config/create",
		with(map[string]string{"Authorization": "Bearer admin", "tenant-id": "1"}), config)
	dispatcher.Close(context.Background())

	if len(logs.access) != 8 || len(failing.access) != 1 || len(failing.errors) != 1 {
		t.Fatalf("访问日志 %d+%d 条，错误日志 %d 条", len(logs.access), len(failing.access), len(failing.errors))
	}
	handled := 0
	for _, log := range append(logs.access, failing.access...) {
		params := strOf(log.RequestParams)
		if strings.Contains(params, "secret") || !strings.Contains(params, `\"key\":\"k\"`) && !strings.Contains(params, `\"path\":\"a.txt\"`) {
			t.Errorf("%s %d: %s", log.RequestURL, log.ResultCode, params)
		}
		if log.OperateModule != nil {
			handled++
		}
	}
	if handled != 1 {
		t.Errorf("只有登录且租户正确的那次匹配到处理器，实际 %d 次", handled)
	}
	if params := failing.errors[0].RequestParams; strings.Contains(params, "secret") || !strings.Contains(params, `\"key\":\"k\"`) {
		t.Errorf("认证系统异常的错误日志: %s", params)
	}
	for _, path := range []string{"", "/admin-api/infra/config/get", "/admin-api/infra/config"} {
		if keys := apilog.FamilySanitizeKeys("POST", "", path); keys != nil {
			t.Errorf("%q 不在规则里，不应有多删的键: %v", path, keys)
		}
	}
	if keys := apilog.FamilySanitizeKeys("GET", "", "/admin-api//infra/config/update"); len(keys) != 1 || keys[0] != "value" {
		t.Errorf("未匹配路由按规整后的路径取键: %v", keys)
	}
}

// TestAccessLogDisabled yudao.access-log.enable=false 时只记错误日志；没有 Dispatcher 时都不记。
func TestAccessLogDisabled(t *testing.T) {
	logs := &memoryLogs{}
	dispatcher := apilog.NewDispatcher(logs)
	router := gin.New()
	router.Use(APILog(APILogConfig{Dispatcher: dispatcher}), Recovery(), Authenticate(apiLogBackend()))
	router.GET("/admin-api/fail", func(c *gin.Context) { Fail(c, errors.New("x")) })
	router.GET("/admin-api/biz", func(c *gin.Context) { Fail(c, exception.Of(1, "业务")) })
	serve(router, "GET", "/admin-api/fail", nil)
	serve(router, "GET", "/admin-api/biz", nil)
	dispatcher.Close(context.Background())
	if len(logs.access) != 0 || len(logs.errors) != 1 {
		t.Errorf("访问日志 %d 条，错误日志 %d 条", len(logs.access), len(logs.errors))
	}
}
