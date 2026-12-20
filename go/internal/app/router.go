package app

import (
	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
)

// newRouter 合并路由：统一经过异常恢复、CORS、API 日志与认证中间件，/admin-api 下每条路由再按访问规则守卫。
// API 日志之内再放一层异常恢复：处理器 panic 时先按系统异常响应（写错误日志、记下结果码），访问日志再记录。
func newRouter(systemModule *system.Module, infraModule *infra.Module, apiLog web.APILogConfig) *gin.Engine {
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	router.HandleMethodNotAllowed = true
	router.RedirectTrailingSlash = false
	router.RedirectFixedPath = false
	router.Use(web.Recovery(), web.CORS(), web.Firewall(), web.APILog(apiLog), web.Recovery(), web.Authenticate(systemModule.SecurityBackend()))
	routes := web.NewRouteGroup(router.Group("/admin-api"))
	router.NoRoute(routes.NoRoute)
	router.NoMethod(routes.NoMethod)
	systemModule.Register(routes)
	infraModule.Register(routes)
	systemModule.RegisterApp(web.NewRouteGroup(router.Group("/app-api")))
	infraModule.WebSocketHandler().Register(router)
	if sseHandler := infraModule.SseHandler(); sseHandler != nil {
		sseHandler.Register(router)
	}
	return router
}
