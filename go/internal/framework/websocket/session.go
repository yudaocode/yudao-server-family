// Package websocket 对应 Java yudao-spring-boot-starter-websocket 的 framework.websocket（9be291b8）：/infra/ws 的握手、
// 会话管理、JSON 消息分发，以及进程内的发送（yudao.websocket.sender-type=local）。业务方经 infra 的发送入口使用。
package websocket

import (
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"

	"yudao-server-family/go/internal/framework/security"
)

const (
	// sendTimeLimit 单次发送的时间上限（ConcurrentWebSocketSessionDecorator 的 sendTimeLimit 5 秒）。
	sendTimeLimit = 5 * time.Second
	// closeWait 发出关闭帧后等待对端回关闭帧的时间，超时直接断开。
	closeWait = 5 * time.Second
	// CloseReplaced 同一用户、同一 clientId、同一租户的新连接替换旧连接时，旧连接的关闭码
	// （WebSocketSessionHandlerDecorator.CLOSE_STATUS_REPLACED）。
	CloseReplaced = 4001
	// CloseTokenInvalid 复核时建连令牌已失效的关闭码与原因（家族差异，见 security.TokenCheck）。
	CloseTokenInvalid  = 4401
	ReasonTokenInvalid = "TOKEN_INVALID"
)

// Session 一个已建立的 WebSocket 连接（Java WebSocketSession，属性里的登录用户与 clientId）。
type Session struct {
	id       string
	conn     *websocket.Conn
	user     security.LoginUser
	clientID string
	// token 建连时认证用的令牌（请求头或 token 参数），定期复核用
	token   string
	writeMu sync.Mutex
	// closing 已发出关闭帧（Java 的会话已关闭，isOpen 为 false）：之后收到的消息不再处理，发送跳过。
	closing atomic.Bool
}

// ID 会话编号。
func (s *Session) ID() string { return s.id }

// UserID 登录用户编号（WebSocketFrameworkUtils#getLoginUserId）。
func (s *Session) UserID() int64 { return s.user.ID }

// UserType 登录用户类型。
func (s *Session) UserType() int { return s.user.UserType }

// TenantID 登录用户的租户（WebSocketFrameworkUtils#getTenantId）。
func (s *Session) TenantID() int64 { return s.user.TenantID }

// sendText 发送文本帧。写入串行（ConcurrentWebSocketSessionDecorator 保证同一会话的发送不并发）；单次写入超过
// sendTimeLimit 或失败时连接已不可靠，直接断开，读循环随之结束并移除会话。
func (s *Session) sendText(text string) error {
	s.writeMu.Lock()
	defer s.writeMu.Unlock()
	_ = s.conn.SetWriteDeadline(time.Now().Add(sendTimeLimit))
	if err := s.conn.WriteMessage(websocket.TextMessage, []byte(text)); err != nil {
		_ = s.conn.Close()
		return err
	}
	return nil
}

// close 发出关闭帧（WebSocketSession#close(CloseStatus)），对端回关闭帧后由读循环断开；对端不回时 closeWait 后
// 读超时断开。
func (s *Session) close(code int, reason string) {
	if !s.closing.CompareAndSwap(false, true) {
		return
	}
	s.writeMu.Lock()
	err := s.conn.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(code, reason), time.Now().Add(sendTimeLimit))
	s.writeMu.Unlock()
	if err != nil {
		_ = s.conn.Close()
		return
	}
	_ = s.conn.SetReadDeadline(time.Now().Add(closeWait))
}
