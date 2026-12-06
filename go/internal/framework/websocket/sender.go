package websocket

import (
	"crypto/rand"
	"encoding/hex"
	"log/slog"

	"yudao-server-family/go/internal/framework/web"
)

// Sender 进程内的发送（LocalWebSocketMessageSender，AbstractWebSocketMessageSender）。tenantID 对应 Java 发送时
// TenantContextHolder 的租户：非 nil 时只投递给这个租户的会话，nil 时不按租户过滤（系统级广播）。
type Sender struct {
	manager *SessionManager
}

// NewSender 创建发送器。
func NewSender(manager *SessionManager) *Sender {
	return &Sender{manager: manager}
}

// message JsonWebSocketMessage：content 是业务消息序列化后的 JSON 文本，整个信封再序列化一次。
type message struct {
	Type    string  `json:"type"`
	Content *string `json:"content"`
}

// Send 发给指定用户的全部会话（send(userType, userId, messageType, messageContent)），返回事件编号。
func (s *Sender) Send(tenantID *int64, userType int, userID int64, messageType string, content *string) string {
	return s.deliver(filterTenant(s.manager.userSessions(userType, userID), tenantID), messageType, content)
}

// SendToUserType 发给指定用户类型的全部会话（send(userType, messageType, messageContent)）。
func (s *Sender) SendToUserType(tenantID *int64, userType int, messageType string, content *string) string {
	return s.deliver(filterTenant(s.manager.typeSessions(userType), tenantID), messageType, content)
}

// SendToSession 发给指定会话（send(sessionId, messageType, messageContent)）：会话不属于 tenantID 时不发，避免
// 伪造的会话编号跨租户投递。
func (s *Sender) SendToSession(tenantID *int64, sessionID, messageType string, content *string) string {
	var sessions []*Session
	if session := s.manager.get(sessionID); session != nil {
		sessions = filterTenant([]*Session{session}, tenantID)
	}
	return s.deliver(sessions, messageType, content)
}

// SendObject 同 Send，content 按 JsonUtils#toJsonString 序列化（WebSocketMessageSender#sendObject）。
func (s *Sender) SendObject(tenantID *int64, userType int, userID int64, messageType string, content any) (string, error) {
	text, err := toJSON(content)
	if err != nil {
		return "", err
	}
	return s.Send(tenantID, userType, userID, messageType, &text), nil
}

// SendObjectToUserType 同 SendToUserType，content 按 JSON 序列化。
func (s *Sender) SendObjectToUserType(tenantID *int64, userType int, messageType string, content any) (string, error) {
	text, err := toJSON(content)
	if err != nil {
		return "", err
	}
	return s.SendToUserType(tenantID, userType, messageType, &text), nil
}

func toJSON(content any) (string, error) {
	body, err := web.Marshal(content)
	return string(body), err
}

func filterTenant(sessions []*Session, tenantID *int64) []*Session {
	if tenantID == nil {
		return sessions
	}
	result := sessions[:0:0]
	for _, session := range sessions {
		if session.user.TenantID == *tenantID {
			result = append(result, session)
		}
	}
	return result
}

// deliver doSend：信封序列化一次，逐个会话发送；单个会话失败只记日志（该连接随之断开），不影响其它会话。
func (s *Sender) deliver(sessions []*Session, messageType string, content *string) string {
	eventID := newEventID()
	if len(sessions) == 0 {
		slog.Debug("WebSocket 消息未匹配到会话", "messageType", messageType, "eventId", eventID)
		return eventID
	}
	payload, err := web.Marshal(message{Type: messageType, Content: content})
	if err != nil {
		slog.Error("WebSocket 消息序列化失败", "messageType", messageType, "error", err)
		return eventID
	}
	for _, session := range sessions {
		if session.closing.Load() {
			slog.Error("WebSocket 会话已关闭", "session", session.id, "messageType", messageType)
			continue
		}
		if err := session.sendText(string(payload)); err != nil {
			slog.Error("WebSocket 消息发送失败", "session", session.id, "messageType", messageType, "error", err)
			continue
		}
		slog.Debug("WebSocket 消息发送成功", "session", session.id, "messageType", messageType, "eventId", eventID)
	}
	return eventID
}

// newEventID hutool IdUtil#fastSimpleUUID：随机 UUID 去掉连字符的 32 位十六进制。
func newEventID() string {
	var id [16]byte
	_, _ = rand.Read(id[:])
	id[6] = id[6]&0x0f | 0x40
	id[8] = id[8]&0x3f | 0x80
	return hex.EncodeToString(id[:])
}
