package websocket

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"log/slog"
	"time"

	"github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/mq"
	"yudao-server-family/go/internal/framework/web"
)

// Sender 本地与跨实例发送（LocalWebSocketMessageSender，AbstractWebSocketMessageSender）。tenantID 对应 Java 发送时
// TenantContextHolder 的租户：非 nil 时只投递给这个租户的会话，nil 时不按租户过滤（系统级广播）。
type Sender struct {
	bus     mq.Bus
	manager *SessionManager
}

// SubscribePush 在服务开始接收请求前建立订阅。
func (s *Sender) SubscribePush(ctx context.Context, client *redis.Client, cfg mq.Config) (mq.Bus, error) {
	bus, err := mq.SubscribePush(ctx, client, cfg, mq.WebSocketChannel, s.receive)
	if err == nil {
		s.bus = bus
	}
	return bus, err
}

// NewSender 创建发送器。
func NewSender(manager *SessionManager) *Sender {
	return &Sender{manager: manager}
}

// message JsonWebSocketMessage：content 是业务消息序列化后的 JSON 文本，整个信封再序列化一次。
type message struct {
	Type    *string `json:"type"`
	Content *string `json:"content"`
}

// Send 发给指定用户的全部会话。
func (s *Sender) Send(tenantID *int64, userType int, userID int64, messageType string, content *string) (string, error) {
	return s.send(nil, tenantID, &userType, &userID, messageType, content)
}

// SendToUserType 发给指定用户类型的全部会话。
func (s *Sender) SendToUserType(tenantID *int64, userType int, messageType string, content *string) (string, error) {
	return s.send(nil, tenantID, &userType, nil, messageType, content)
}

// SendToSession 只投递给指定会话。
func (s *Sender) SendToSession(tenantID *int64, sessionID, messageType string, content *string) (string, error) {
	return s.send(&sessionID, tenantID, nil, nil, messageType, content)
}

func (s *Sender) send(target *string, tenant *int64, kind *int, user *int64, typ string, content *string) (string, error) {
	p := mq.Push{TenantID: web.LongPtr(tenant), UserType: kind, UserID: web.LongPtr(user), MessageType: &typ, Content: content, EventID: new(newEventID()), Timestamp: new(web.Long(time.Now().UnixMilli()))}
	if s.bus != nil {
		return *p.EventID, s.bus.Publish(target, p)
	}
	s.receive(target, p)
	return *p.EventID, nil
}

func (s *Sender) receive(target *string, p mq.Push) {
	var sessions []*Session
	switch {
	case target != nil:
		if session := s.manager.get(*target); session != nil {
			sessions = []*Session{session}
		}
	case p.UserType != nil && p.UserID != nil:
		sessions = s.manager.userSessions(*p.UserType, int64(*p.UserID))
	case p.UserType != nil:
		sessions = s.manager.typeSessions(*p.UserType)
	}
	s.deliver(filterTenant(sessions, (*int64)(p.TenantID)), p)
}

// SendObject 同 Send，content 按 JsonUtils#toJsonString 序列化（WebSocketMessageSender#sendObject）。
func (s *Sender) SendObject(tenantID *int64, userType int, userID int64, messageType string, content any) (string, error) {
	text, err := toJSON(content)
	if err != nil {
		return "", err
	}
	return s.Send(tenantID, userType, userID, messageType, &text)
}

// SendObjectToUserType 同 SendToUserType，content 按 JSON 序列化。
func (s *Sender) SendObjectToUserType(tenantID *int64, userType int, messageType string, content any) (string, error) {
	text, err := toJSON(content)
	if err != nil {
		return "", err
	}
	return s.SendToUserType(tenantID, userType, messageType, &text)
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
func (s *Sender) deliver(sessions []*Session, p mq.Push) {
	messageType, eventID := str.Value(p.MessageType), str.Value(p.EventID)
	if len(sessions) == 0 {
		slog.Debug("WebSocket 消息未匹配到会话", "messageType", messageType, "eventId", eventID)
		return
	}
	payload, err := web.Marshal(message{Type: p.MessageType, Content: p.Content})
	if err != nil {
		slog.Error("WebSocket 消息序列化失败", "messageType", messageType, "error", err)
		return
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
	return
}

// newEventID hutool IdUtil#fastSimpleUUID：随机 UUID 去掉连字符的 32 位十六进制。
func newEventID() string {
	var id [16]byte
	_, _ = rand.Read(id[:])
	id[6] = id[6]&0x0f | 0x40
	id[8] = id[8]&0x3f | 0x80
	return hex.EncodeToString(id[:])
}
