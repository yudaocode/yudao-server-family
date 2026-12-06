// Package api infra 对 system 公开的能力（Java yudao-module-infra 的 api 包）；system 只经这里调用 infra。
package api

// WebSocketSenderAPI Java api/websocket 的 WebSocketSenderApi：经 WebSocket 推送给在线用户。
type WebSocketSenderAPI interface {
	// SendObject 发给指定用户类型的全部在线连接，content 按 JSON 序列化（sendObject(userType, messageType,
	// messageContent)）。tenantID 是 Java 发送时上下文的租户，非 nil 时只发给这个租户的连接。
	SendObject(tenantID *int64, userType int, messageType string, content any) error
}

// SseSenderAPI Java api/sse 的 SseSenderApi：经 SSE 推送给在线用户。SSE 关闭（yudao.sse.enable=false）时不发送、
// 不报错。
type SseSenderAPI interface {
	// SendObject 规则同 WebSocketSenderAPI.SendObject。
	SendObject(tenantID *int64, userType int, messageType string, content any) error
}
