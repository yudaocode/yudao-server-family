package sse

// CloseReason SseCloseReasonEnum：关闭事件里的原因、是否建议重连与说明。
type CloseReason struct {
	name        string
	reconnect   bool
	description string
}

var (
	// ReasonReplaced 同一用户、同一 clientId 的新连接顶替旧连接。
	ReasonReplaced = CloseReason{"REPLACED", false, "同一客户端重新连接，旧连接被替换"}
	// ReasonClientClose 客户端调用 /close 主动关闭。
	ReasonClientClose = CloseReason{"CLIENT_CLOSE", false, "客户端主动关闭"}
	// ReasonShutdown 服务停机。
	ReasonShutdown = CloseReason{"SHUTDOWN", true, "服务端停机，请重连其它节点"}
	// ReasonTokenInvalid 连接时的访问令牌已过期。
	ReasonTokenInvalid = CloseReason{"TOKEN_INVALID", false, "访问令牌已失效，请重新登录"}
)

func (r CloseReason) String() string { return r.name }
