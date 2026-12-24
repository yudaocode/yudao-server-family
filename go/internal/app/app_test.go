package app

import (
	"bufio"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/mq"
	"yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
)

// TestRegisteredRoutesHaveJavaMetadata 每条已登记的路由都能在 Java 控制器生成的表里查到模块与操作名
// （访问日志的 operate_module、operate_name）。只装配路由，不连库；SSE 打开以便登记全部路由。/admin-api 之外的路由
// （WebSocket 的 /infra/ws、SSE 的 /infra/sse/*）不经过 API 日志，不在表里。
func TestRegisteredRoutesHaveJavaMetadata(t *testing.T) {
	sseConfig := sse.DefaultConfig()
	sseConfig.Enable = true
	infraModule := infra.New(nil, nil, infra.Config{WebSocketEnable: true, SSE: sseConfig})
	defer infraModule.SseHandler().Shutdown()
	router := newRouter(system.New(nil, nil, nil, system.Config{}, system.InfraAPI{}), infraModule, web.APILogConfig{}, false)
	routes := router.Routes()
	if len(routes) == 0 {
		t.Fatal("没有登记任何路由")
	}
	for _, route := range routes {
		if !strings.HasPrefix(route.Path, "/admin-api/") {
			continue
		}
		if _, ok := apilog.LookupRoute(route.Method, route.Path); !ok {
			t.Errorf("%s %s 不在 Java 路由表里", route.Method, route.Path)
		}
	}
}

// TestWebSocketSwitch YUDAO_WEBSOCKET_ENABLE 默认开启；关闭时 /infra/ws 按未知地址处理，发送入口与跨实例订阅都不生效，
// SSE 不受影响。
func TestWebSocketSwitch(t *testing.T) {
	t.Setenv("YUDAO_DATABASE_URL", "mysql://u:p@127.0.0.1:1/db")
	t.Setenv("YUDAO_REDIS_URL", "redis://127.0.0.1:1/0")
	for value, enable := range map[string]bool{"": true, "true": true, "false": false} {
		t.Setenv(envWebSocketEnable, value)
		cfg, err := LoadConfig()
		if err != nil || cfg.WebSocketEnable != enable {
			t.Fatalf("%q：%v", value, err)
		}
		sseConfig := sse.DefaultConfig()
		sseConfig.Enable = true
		infraModule := infra.New(nil, nil, infra.Config{WebSocketEnable: cfg.WebSocketEnable, SSE: sseConfig})
		defer infraModule.SseHandler().Shutdown()
		router := newRouter(system.New(nil, nil, nil, system.Config{}, system.InfraAPI{}), infraModule, web.APILogConfig{}, true)
		// 匿名：开启时握手拦截返回空响应体，关闭时未登记的地址要求登录
		recorder := httptest.NewRecorder()
		router.ServeHTTP(recorder, httptest.NewRequest("GET", "/infra/ws", nil))
		if body := recorder.Body.String(); (body == "") != enable || !enable && !strings.Contains(body, `"code":401`) {
			t.Errorf("%q：/infra/ws 返回 %q", value, body)
		}
		recorder = httptest.NewRecorder()
		router.ServeHTTP(recorder, httptest.NewRequest("GET", "/v3/api-docs", nil))
		if body := recorder.Body.String(); strings.Contains(body, `"/infra/ws"`) != enable || !strings.Contains(body, `"/infra/sse/connect"`) {
			t.Errorf("%q：接口文档里的推送地址不对", value)
		}
		if err := infraModule.WebSocketSenderAPI().SendObject(nil, 2, "notice-push", "x"); err != nil {
			t.Errorf("%q：%v", value, err)
		}
		if !enable {
			closePush, err := infraModule.SubscribePush(t.Context(), nil, mq.Config{Type: "redis"}, mq.Config{Type: "local"})
			if err != nil {
				t.Fatal(err)
			}
			closePush()
		}
	}
	t.Setenv(envWebSocketEnable, "off")
	if _, err := LoadConfig(); err == nil {
		t.Error("无效的开关未被拒绝")
	}
}

// TestServerOptions 正式服务对 `OPTIONS *` 的应答与 Tomcat 相同：200、空响应体、带 Allow，不带 CORS 响应头。
func TestServerOptions(t *testing.T) {
	infraModule := infra.New(nil, nil, infra.Config{})
	router := newRouter(system.New(nil, nil, nil, system.Config{}, system.InfraAPI{}), infraModule, web.APILogConfig{}, false)
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := newServer(router)
	go func() { _ = server.Serve(listener) }()
	defer func() { _ = server.Close() }()
	conn, err := net.Dial("tcp", listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := fmt.Fprint(conn, "OPTIONS * HTTP/1.1\r\nHost: localhost\r\nOrigin: http://localhost\r\nConnection: close\r\n\r\n"); err != nil {
		t.Fatal(err)
	}
	response, err := http.ReadResponse(bufio.NewReader(conn), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = response.Body.Close() }()
	if response.StatusCode != http.StatusOK || response.ContentLength != 0 || response.Header.Get("Allow") != "GET, HEAD, POST, PUT, DELETE, OPTIONS" ||
		response.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Errorf("%d %v", response.StatusCode, response.Header)
	}
}
