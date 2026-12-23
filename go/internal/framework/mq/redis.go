package mq

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"strconv"
	"time"

	"github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/web"
)

const (
	WebSocketChannel = "RedisWebSocketMessage"
	SSEChannel       = "RedisSseMessage"
)

// Push 是两个通道共用的消息内容。保留 Java Long 的数字与字符串两种表示；字段都可以为 null，同 Java 的消息类。
type Push struct {
	UserType    *int      `json:"userType"`
	UserID      *web.Long `json:"userId"`
	MessageType *string   `json:"messageType"`
	Content     *string   `json:"messageContent"`
	EventID     *string   `json:"eventId"`
	TenantID    *web.Long `json:"tenantId"`
	Timestamp   *web.Long `json:"timestamp"`
}

func (p Push) headers() map[string]string {
	headers := map[string]string{}
	if p.TenantID != nil {
		headers["tenant-id"] = strconv.FormatInt(int64(*p.TenantID), 10)
	}
	return headers
}

type socketWire struct {
	Headers   *map[string]string `json:"headers,omitempty"`
	SessionID *string            `json:"sessionId"`
	Push
}
type sseWire struct {
	ConnectionID *string `json:"connectionId"`
	Push
}
type sseEnvelope struct {
	Headers map[string]string `json:"headers"`
	Message *sseWire          `json:"message"`
}

func encode(channel string, target *string, p Push) ([]byte, error) {
	if channel == SSEChannel {
		return web.Marshal(sseEnvelope{p.headers(), &sseWire{target, p}})
	}
	headers := p.headers()
	return web.Marshal(socketWire{&headers, target, p})
}

// 反序列化时也接受 Jackson 的数字字符串，非法编号不能退化为广播。
type number int64

func (n *number) UnmarshalJSON(b []byte) error {
	var text json.Number
	if err := json.Unmarshal(b, &text); err != nil {
		return err
	}
	v, err := text.Int64()
	*n = number(v)
	return err
}

type incoming struct {
	Headers      map[string]string `json:"headers"`
	SessionID    *string           `json:"sessionId"`
	ConnectionID *string           `json:"connectionId"`
	UserType     *number           `json:"userType"`
	UserID       *number           `json:"userId"`
	TenantID     *number           `json:"tenantId"`
	MessageType  *string           `json:"messageType"`
	Content      *string           `json:"messageContent"`
	EventID      *string           `json:"eventId"`
	Timestamp    *number           `json:"timestamp"`
}

func decode(channel string, b []byte) (*string, Push, error) {
	return parse("redis", channel, b, nil)
}

// parse 解析 sender（Config.Type）收到的报文，tenant 是消息的租户头，没有时为 nil；Redis 的头在报文里。Java 各中间件对租户头的
// 处理不同（实跑：output/opus56-go/bus-probe）：
//   - Redis、Kafka、RabbitMQ 的头不是编号时不投递，报文体带租户也一样；
//   - RocketMQ 忽略不是编号的头，按报文体的租户投递。报文体也没有租户时 Java 会投给所有租户，这里不投递；
//   - 空串在 Redis、RocketMQ 上按没有处理，在 Kafka、RabbitMQ 上不是编号。
func parse(sender, channel string, b []byte, tenant *string) (*string, Push, error) {
	var m incoming
	if sender == "redis" && channel == SSEChannel {
		var env struct {
			Headers map[string]string `json:"headers"`
			Message *incoming         `json:"message"`
		}
		if err := json.Unmarshal(b, &env); err != nil {
			return nil, Push{}, err
		}
		if env.Message == nil {
			return nil, Push{}, fmt.Errorf("缺少 SSE 消息体")
		}
		m = *env.Message
		m.Headers = env.Headers
	} else if err := json.Unmarshal(b, &m); err != nil {
		return nil, Push{}, err
	}
	if sender == "redis" {
		tenant = new(m.Headers["tenant-id"])
	}
	if tenant != nil && *tenant == "" && (sender == "redis" || sender == "rocketmq") {
		tenant = nil
	}
	var headerTenant *number
	if tenant != nil {
		v, err := strconv.ParseInt(*tenant, 10, 64)
		if err != nil && (sender != "rocketmq" || m.TenantID == nil) {
			return nil, Push{}, err
		}
		headerTenant = (*number)(&v)
	}
	target := m.SessionID
	if channel == SSEChannel {
		target = m.ConnectionID
	} else if m.TenantID == nil {
		m.TenantID = headerTenant
	}
	p := Push{UserID: (*web.Long)(m.UserID), TenantID: (*web.Long)(m.TenantID), MessageType: m.MessageType, Content: m.Content, EventID: m.EventID, Timestamp: (*web.Long)(m.Timestamp)}
	if m.UserType != nil {
		v := int(*m.UserType)
		p.UserType = &v
	}
	// 会话、连接编号为空串时按没有指定处理（Java 用 StrUtil.isNotEmpty 判断）
	if target != nil && *target == "" {
		target = nil
	}
	return target, p, nil
}

// Redis 仅通过订阅回送到本机，避免发布实例重复投递。
type Redis struct {
	client  *redis.Client
	channel string
	sub     *redis.PubSub
	done    chan struct{}
}

// SubscribeRedis 等待订阅确认后才允许启动 HTTP 监听。
func SubscribeRedis(ctx context.Context, client *redis.Client, channel string, deliver func(*string, Push)) (*Redis, error) {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	sub := client.Subscribe(ctx, channel)
	if _, err := sub.ReceiveTimeout(ctx, 5*time.Second); err != nil {
		_ = sub.Close()
		return nil, err
	}
	r := &Redis{client, channel, sub, make(chan struct{})}
	go func() {
		defer close(r.done)
		for msg := range sub.Channel() {
			target, p, err := decode(channel, []byte(msg.Payload))
			if err != nil {
				slog.Warn("忽略无效推送消息", "channel", channel)
				continue
			}
			deliver(target, p)
		}
	}()
	return r, nil
}

// Publish 按通道序列化并发布一次消息。
func (r *Redis) Publish(target *string, p Push) error {
	b, err := encode(r.channel, target, p)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	return r.client.Publish(ctx, r.channel, b).Err()
}

// Close 停止订阅并等待消费结束。
func (r *Redis) Close() {
	_ = r.sub.Close()
	<-r.done
}
