// Package sse 服务端推送（Java yudao-spring-boot-starter-websocket 的 framework.sse）：/infra/sse/connect 建立
// text/event-stream 长连接，/infra/sse/close 关闭自己的连接，按用户与租户投递消息、定时心跳。只有 local 发送者
// （进程内投递），与 WebSocket 一致。
package sse

import (
	"strconv"
	"strings"
	"unicode"

	"yudao-server-family/go/internal/framework/web"
)

// 事件名（SseEventEncoder）。
const (
	eventConnected = "connected"
	eventClose     = "close"
	eventDefault   = "message"
)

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

// 帧的写法与 Spring 6.2.19 SseEmitter.SseEventBuilderImpl 一致：字段依次写成 `名称:值\n`，注释为 `:文本\n`，
// 末尾再加一个 `\n`。data 都是 Jackson 输出的单行 JSON（字符串里的换行已转义），所以只有一行 `data:`。

// encodeMessage SseEventEncoder#encodeMessage：event 为去掉 CR/LF 后的消息类型（空白时为 message），id 为事件编号，
// data 为 {type, content, eventId, timestamp}。
func encodeMessage(m message) ([]byte, error) {
	data, err := web.Marshal(struct {
		Type      *string  `json:"type"`
		Content   *string  `json:"content"`
		EventID   string   `json:"eventId"`
		Timestamp web.Long `json:"timestamp"`
	}{m.messageType, m.content, m.eventID, web.Long(m.timestamp)})
	if err != nil {
		return nil, err
	}
	name := eventDefault
	if m.messageType != nil {
		if sanitized := sanitizeField(*m.messageType); !isBlank(sanitized) {
			name = sanitized
		}
	}
	var b strings.Builder
	b.WriteString("event:" + name + "\n")
	if id := sanitizeField(m.eventID); id != "" {
		b.WriteString("id:" + id + "\n")
	}
	b.WriteString("data:" + string(data) + "\n\n")
	return []byte(b.String()), nil
}

// encodeConnected SseEventEncoder#encodeConnected：先写 retry，再写 connected 事件，data 为
// {connectionId, heartbeatInterval, retryInterval, serverTime}（毫秒）。
func encodeConnected(connectionID string, heartbeatMillis, retryMillis, serverTime int64) []byte {
	data, _ := web.Marshal(struct {
		ConnectionID      string   `json:"connectionId"`
		HeartbeatInterval web.Long `json:"heartbeatInterval"`
		RetryInterval     web.Long `json:"retryInterval"`
		ServerTime        web.Long `json:"serverTime"`
	}{connectionID, web.Long(heartbeatMillis), web.Long(retryMillis), web.Long(serverTime)})
	return []byte("retry:" + strconv.FormatInt(retryMillis, 10) + "\nevent:" + eventConnected + "\ndata:" + string(data) + "\n\n")
}

// encodeClose SseEventEncoder#encodeClose：data 为 {reason, reconnect, message}。
func encodeClose(reason CloseReason) []byte {
	data, _ := web.Marshal(struct {
		Reason    string `json:"reason"`
		Reconnect bool   `json:"reconnect"`
		Message   string `json:"message"`
	}{reason.name, reason.reconnect, reason.description})
	return []byte("event:" + eventClose + "\ndata:" + string(data) + "\n\n")
}

// encodeHeartbeat SseEventEncoder#encodeHeartbeat：注释行 `:ping {毫秒}`。
func encodeHeartbeat(now int64) []byte {
	return []byte(":ping " + strconv.FormatInt(now, 10) + "\n\n")
}

// sanitizeField 去掉 CR、LF（SseEventEncoder#sanitizeField）。
func sanitizeField(value string) string {
	return strings.NewReplacer("\r", "", "\n", "").Replace(value)
}

// isBlank hutool StrUtil#isBlank：全部是 CharUtil#isBlankChar 的字符（含空串）。
func isBlank(value string) bool {
	for _, r := range value {
		if !isBlankChar(r) {
			return false
		}
	}
	return true
}

// isBlankChar hutool CharUtil#isBlankChar：Character#isWhitespace 或 isSpaceChar，另加几个不可见字符。
func isBlankChar(r rune) bool {
	switch {
	case unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp):
		return true
	case r >= '\t' && r <= '\r', r >= 0x1c && r <= 0x1f:
		return true
	}
	switch r {
	case 0xfeff, 0x202a, 0x0000, 0x3164, 0x2800, 0x180e:
		return true
	}
	return false
}
