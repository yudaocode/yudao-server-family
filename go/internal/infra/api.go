package infra

import (
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/infra/config"
	"yudao-server-family/go/internal/infra/sse"
	"yudao-server-family/go/internal/infra/websocket"
)

// WebSocketSenderAPI 给 system 的 WebSocket 发送入口，WebSocket 关闭时不发送、不报错。
func (m *Module) WebSocketSenderAPI() api.WebSocketSenderAPI {
	return websocket.NewSenderAPI(m.sender)
}

// ConfigAPI 给 system 的参数配置读取（如 system.user.register-enabled）。
func (m *Module) ConfigAPI() api.ConfigAPI {
	return config.NewAPI(m.configs)
}

// SseSenderAPI 给 system 的 SSE 发送入口，SSE 关闭时不发送、不报错。
func (m *Module) SseSenderAPI() api.SseSenderAPI {
	return sse.NewSenderAPI(m.sseSender)
}
