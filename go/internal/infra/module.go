// Package infra 基础设施模块的装配：构造各功能的 service 与 handler 并登记路由。
//
// infra 不引用 system；system 需要 infra 的能力时只经 internal/infra/api。
package infra

import (
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/web"
	frameworkws "yudao-server-family/go/internal/framework/websocket"
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/infra/config"
	"yudao-server-family/go/internal/infra/file"
	"yudao-server-family/go/internal/infra/logger"
	"yudao-server-family/go/internal/infra/model"
	"yudao-server-family/go/internal/infra/sse"
	"yudao-server-family/go/internal/infra/websocket"
)

// Module infra 模块。
type Module struct {
	logs      *logger.Service
	webSocket *frameworkws.Handler
	sender    *frameworkws.Sender
	handlers  []interface{ Register(web.RouteGroup) }
}

// New 装配 infra 模块。
func New(gdb *gorm.DB) *Module {
	configs := config.NewService(gdb)
	logs := logger.NewService(gdb)
	fileConfigs := file.NewConfigService(gdb)
	sessions := frameworkws.NewSessionManager()
	sender := frameworkws.NewSender(sessions)
	return &Module{
		logs:      logs,
		webSocket: frameworkws.NewHandler(sessions, websocket.NewDemoListener(sender)),
		sender:    sender,
		handlers: []interface{ Register(web.RouteGroup) }{
			config.NewHandler(configs),
			logger.NewHandler(logs),
			file.NewConfigHandler(fileConfigs),
			file.NewHandler(file.NewService(gdb, fileConfigs)),
		},
	}
}

// APILogWriter API 访问日志与错误日志的写入（Java ApiAccessLogApiImpl、ApiErrorLogApiImpl）。
func (m *Module) APILogWriter() apilog.Writer {
	return m.logs
}

// WebSocketHandler /infra/ws 的握手与会话（登记在根路由上，不在 /admin-api 下）。
func (m *Module) WebSocketHandler() *frameworkws.Handler {
	return m.webSocket
}

// WebSocketSenderAPI 给 system 的 WebSocket 发送入口。
func (m *Module) WebSocketSenderAPI() api.WebSocketSenderAPI {
	return websocket.NewSenderAPI(m.sender)
}

// SseSenderAPI 给 system 的 SSE 发送入口。
func (m *Module) SseSenderAPI() api.SseSenderAPI {
	return sse.SenderAPI{}
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	return model.RequiredColumns()
}

// Register 登记 infra 的全部路由。
func (m *Module) Register(routes web.RouteGroup) {
	for _, handler := range m.handlers {
		handler.Register(routes)
	}
}
