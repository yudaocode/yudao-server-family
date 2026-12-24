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

// TestServerConnector 正式服务在路由之外的应答，都不带 CORS 响应头（预检请求也一样）。`OPTIONS *` 与 Tomcat 连接器相同：空响应体、
// 带 Allow，主机合法时为 200，不合法时为 400。其它请求的主机写法不合法时为 400，响应体为空（Tomcat 是 HTML 错误页）；
// 合法的主机照常进入路由。
func TestServerConnector(t *testing.T) {
	infraModule := infra.New(nil, nil, infra.Config{})
	router := newRouter(system.New(nil, nil, nil, system.Config{}, system.InfraAPI{}), infraModule, web.APILogConfig{}, false)
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := newServer(router)
	go func() { _ = server.Serve(listener) }()
	defer func() { _ = server.Close() }()
	for _, c := range []struct {
		request, host string
		status        int
		allow         string
		routed        bool
	}{
		{"OPTIONS *", "localhost", http.StatusOK, "GET, HEAD, POST, PUT, DELETE, OPTIONS", false},
		{"OPTIONS *", "a_b", http.StatusBadRequest, "GET, HEAD, POST, PUT, DELETE, OPTIONS", false},
		{"GET /", "a_b", http.StatusBadRequest, "", false},
		{"GET /", "a..b", http.StatusBadRequest, "", false},
		{"GET /", "localhost:8a", http.StatusBadRequest, "", false},
		{"OPTIONS /", "a_b", http.StatusBadRequest, "", false},
		{"GET /", "my-host.example.com:48080", http.StatusOK, "", true},
		{"GET /", listener.Addr().String(), http.StatusOK, "", true},
		{"GET /", "[::1]:48080", http.StatusOK, "", true},
		{"OPTIONS /", "localhost", http.StatusOK, "", true},
	} {
		conn, err := net.Dial("tcp", listener.Addr().String())
		if err != nil {
			t.Fatal(err)
		}
		if _, err := fmt.Fprintf(conn, "%s HTTP/1.1\r\nHost: %s\r\nOrigin: http://other\r\nAccess-Control-Request-Method: GET\r\nConnection: close\r\n\r\n",
			c.request, c.host); err != nil {
			t.Fatal(err)
		}
		response, err := http.ReadResponse(bufio.NewReader(conn), nil)
		if err != nil {
			t.Fatal(err)
		}
		_, _ = response.Body.Close(), conn.Close()
		if response.StatusCode != c.status || response.Header.Get("Allow") != c.allow || !c.routed && response.ContentLength != 0 ||
			(response.Header.Get("Access-Control-Allow-Origin") != "") != c.routed {
			t.Errorf("%s Host %s：%d %v", c.request, c.host, response.StatusCode, response.Header)
		}
	}
}
