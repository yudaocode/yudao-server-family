package app

import (
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/apilog"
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
	infraModule := infra.New(nil, nil, infra.Config{SSE: sseConfig})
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
