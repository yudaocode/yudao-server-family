package app

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
)

func TestOpenAPI(t *testing.T) {
	t.Setenv("YUDAO_DATABASE_URL", "mysql://u:p@127.0.0.1:1/db")
	t.Setenv("YUDAO_REDIS_URL", "redis://127.0.0.1:1/0")
	t.Setenv("YUDAO_OPENAPI_ENABLE", "")
	cfg, err := LoadConfig()
	if err != nil || cfg.OpenAPIEnable {
		t.Fatal("OpenAPI 应默认关闭", err)
	}
	sys := system.New(nil, nil, nil, system.Config{}, system.InfraAPI{})
	stream := sse.DefaultConfig()
	stream.Enable = true
	in := infra.New(nil, nil, infra.Config{WebSocketEnable: true, SSE: stream})
	defer in.SseHandler().Shutdown()
	req := httptest.NewRequest(http.MethodGet, "/v3/api-docs", nil)
	off := httptest.NewRecorder()
	newRouter(sys, in, web.APILogConfig{}, cfg.OpenAPIEnable).ServeHTTP(off, req)
	if strings.Contains(off.Body.String(), `"openapi"`) {
		t.Fatal("未开启时暴露了文档")
	}
	t.Setenv("YUDAO_OPENAPI_ENABLE", "true")
	cfg, err = LoadConfig()
	if err != nil {
		t.Fatal(err)
	}
	r := newRouter(sys, in, web.APILogConfig{}, cfg.OpenAPIEnable)
	out := httptest.NewRecorder()
	r.ServeHTTP(out, req)
	var doc struct {
		OpenAPI string
		Paths   map[string]map[string]struct {
			Security   []map[string][]string
			Parameters []struct {
				Name, In string
				Required bool
			}
			RequestBody json.RawMessage
		}
		Components struct {
			Schemas map[string]struct{ Required []string }
		}
	}
	if err = json.Unmarshal(out.Body.Bytes(), &doc); err != nil || doc.OpenAPI == "" || out.Code != 200 {
		t.Fatal(err, out.Code, out.Body.String())
	}
	pathParams := regexp.MustCompile(`[:*](\w+)`)
	n := 0
	for _, route := range r.Routes() {
		if route.Method == "HEAD" || route.Path == req.URL.Path || route.Path == "/infra/ws" && route.Method != "GET" {
			continue
		}
		path := pathParams.ReplaceAllString(route.Path, "{$1}")
		if _, ok := doc.Paths[path][strings.ToLower(route.Method)]; !ok {
			t.Errorf("缺少 %s %s", route.Method, path)
		}
		n++
	}
	total := 0
	for _, item := range doc.Paths {
		total += len(item)
	}
	if n != total {
		t.Fatalf("路由 %d，文档 %d", n, total)
	}
	t.Logf("路径 %d，操作 %d", len(doc.Paths), total)
	auth := "/admin-api/system/auth/"
	login := doc.Paths[auth+"login"]["post"]
	if len(login.Security) != 0 || !strings.Contains(string(login.RequestBody), "AuthLoginReqVO") || len(login.Parameters) != 1 || login.Parameters[0].In != "header" || login.Parameters[0].Name != "tenant-id" || !login.Parameters[0].Required {
		t.Fatal("登录参数或权限错误", login)
	}
	if strings.Join(doc.Components.Schemas["auth.AuthLoginReqVO"].Required, ",") != "username,password" {
		t.Fatal("用户名与密码必填")
	}
	refresh := doc.Paths[auth+"refresh-token"]["post"]
	found := false
	for _, param := range refresh.Parameters {
		if param.In == "query" && param.Name == "refreshToken" && param.Required {
			found = true
		}
	}
	if !found || refresh.RequestBody != nil {
		t.Fatal("刷新令牌应在查询参数中")
	}
	for _, p := range []string{auth + "get-permission-info", "/admin-api/infra/config/get", "/admin-api/system/user/get"} {
		if len(doc.Paths[p]["get"].Security) != 1 {
			t.Errorf("缺少鉴权 %s", p)
		}
	}
}
