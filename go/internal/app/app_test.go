package app

import (
	"testing"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
)

// TestRegisteredRoutesHaveJavaMetadata 每条已登记的路由都能在 Java 控制器生成的表里查到模块与操作名
// （访问日志的 operate_module、operate_name）。只装配路由，不连库。
func TestRegisteredRoutesHaveJavaMetadata(t *testing.T) {
	router := newRouter(system.New(nil, nil, nil, system.Config{}), infra.New(nil), web.APILogConfig{})
	routes := router.Routes()
	if len(routes) == 0 {
		t.Fatal("没有登记任何路由")
	}
	for _, route := range routes {
		if _, ok := apilog.LookupRoute(route.Method, route.Path); !ok {
			t.Errorf("%s %s 不在 Java 路由表里", route.Method, route.Path)
		}
	}
}
