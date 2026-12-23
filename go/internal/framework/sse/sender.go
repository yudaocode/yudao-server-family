package sse

import (
	"context"
	"log/slog"
	"time"

	"github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/mq"
	"yudao-server-family/go/internal/framework/web"
)

// message SseMessage。
type message struct {
	connectionID string
	userType     *int
	userID       *int64
	messageType  *string
	content      *string
	eventID      *string
	tenantID     *int64
	timestamp    *web.Long
}

// Sender 本地与跨实例发送（LocalSseMessageSender、SseMessageSender）。tenantID 对应 Java 发送时 TenantContextHolder 的
// 租户：非 nil 时只投递给这个租户的连接，nil 时不按租户过滤。
type Sender struct {
	bus             mq.Bus
	manager         *Manager
	sendTimeout     time.Duration
	maxSendFailures int
}

// SubscribePush 在服务开始接收请求前建立订阅。
func (s *Sender) SubscribePush(ctx context.Context, client *redis.Client, cfg mq.Config) (mq.Bus, error) {
	bus, err := mq.SubscribePush(ctx, client, cfg, mq.SSEChannel, s.receive)
	if err == nil {
		s.bus = bus
	}
	return bus, err
}

// NewSender 创建发送器。
func NewSender(manager *Manager, sendTimeout time.Duration, maxSendFailures int) *Sender {
	return &Sender{manager: manager, sendTimeout: sendTimeout, maxSendFailures: maxSendFailures}
}

// Send send(connectionId, userType, userId, messageType, messageContent)：connectionID 非空时只发这条连接；否则
// userType、userID 都有时发给该用户，只有 userType 时发给该类型的全部用户；返回事件编号。
func (s *Sender) Send(tenantID *int64, connectionID string, userType *int, userID *int64, messageType string, content *string) (string, error) {
	m := message{
		connectionID: connectionID, userType: userType, userID: userID, messageType: &messageType, content: content,
		eventID: new(randomHex()), tenantID: tenantID, timestamp: new(web.Long(time.Now().UnixMilli())),
	}
	if s.bus != nil {
		var target *string
		if connectionID != "" {
			target = &connectionID
		}
		return *m.eventID, s.bus.Publish(target, mq.Push{UserType: userType, UserID: web.LongPtr(userID), MessageType: &messageType, Content: content, EventID: m.eventID, TenantID: web.LongPtr(tenantID), Timestamp: m.timestamp})
	}
	s.deliver(m)
	return *m.eventID, nil
}

// SendObjectToUserType sendObject(userType, messageType, messageContent)：content 按 JsonUtils#toJsonString 序列化。
func (s *Sender) SendObjectToUserType(tenantID *int64, userType int, messageType string, content any) (string, error) {
	body, err := web.Marshal(content)
	if err != nil {
		return "", err
	}
	text := string(body)
	return s.Send(tenantID, "", &userType, nil, messageType, &text)
}

func (s *Sender) receive(target *string, p mq.Push) {
	m := message{userType: p.UserType, userID: (*int64)(p.UserID), messageType: p.MessageType, content: p.Content, eventID: p.EventID, tenantID: (*int64)(p.TenantID), timestamp: p.Timestamp}
	if target != nil {
		m.connectionID = *target
	}
	s.deliver(m)
}

func (s *Sender) deliver(m message) {
	connections := s.connectionsOf(m)
	if len(connections) == 0 {
		slog.Debug("SSE 消息未匹配到连接", "connection", m.connectionID, "tenantId", m.tenantID, "userType", m.userType,
			"userId", m.userID, "messageType", str.Value(m.messageType))
		return
	}
	frame, err := encodeMessage(m)
	if err != nil {
		slog.Error("SSE 消息编码失败", "eventId", str.Value(m.eventID), "error", err)
		return
	}
	for _, connection := range connections {
		s.sendTo(connection, frame, m)
	}
}

// sendTo SseMessageSender#doSend：写出失败直接移除连接；等锁超时跳过，连续失败达到上限时移除。
func (s *Sender) sendTo(connection *Connection, frame []byte, m message) {
	eventID := str.Value(m.eventID)
	switch connection.send(frame, s.sendTimeout) {
	case sendSuccess:
		slog.Info("SSE 发送消息成功", "connection", connection.id, "eventId", eventID, "messageType", str.Value(m.messageType))
	case sendFailed:
		slog.Warn("SSE 发送消息失败，移除连接", "connection", connection.id, "eventId", eventID)
		s.manager.abort(connection)
	default:
		failures := int(connection.failures.Load())
		slog.Warn("SSE 等待发送锁超时，跳过消息", "connection", connection.id, "eventId", eventID, "failures", failures)
		if failures >= s.maxSendFailures {
			s.manager.abort(connection)
		}
	}
}

// connectionsOf SseMessageSender#getConnectionList：指定连接时连接不属于消息租户则不投递。
func (s *Sender) connectionsOf(m message) []*Connection {
	if m.connectionID != "" {
		connection := s.manager.get(m.connectionID)
		if connection == nil {
			return nil
		}
		if m.tenantID != nil && *m.tenantID != connection.tenantID {
			slog.Warn("SSE 连接租户与消息租户不匹配，忽略投递", "connection", connection.id, "tenantId", connection.tenantID,
				"messageTenantId", *m.tenantID)
			return nil
		}
		return []*Connection{connection}
	}
	switch {
	case m.userType != nil && m.userID != nil:
		return s.manager.userConnections(m.tenantID, *m.userType, *m.userID)
	case m.userType != nil:
		return s.manager.typeConnections(m.tenantID, *m.userType)
	}
	return nil
}
