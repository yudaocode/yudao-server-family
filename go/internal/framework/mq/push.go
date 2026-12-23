package mq

import (
	"context"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/config"
	"yudao-server-family/go/internal/framework/web"
)

// Config 两种推送协议独立选择发送器，地址仅在启用该中间件时读取。
type Config struct {
	Type, Topic, Group, Exchange, Queue string
	address                             string
}

// LoadConfig 读取 websocket 或 sse 发送器。
func LoadConfig(protocol string) (Config, error) {
	prefix := "YUDAO_" + strings.ToUpper(protocol) + "_SENDER_"
	name := "yudao-server-" + protocol
	c := Config{
		Type:     strings.ToLower(config.EnvOr(prefix+"TYPE", "local")),
		Topic:    config.EnvOr(prefix+"TOPIC", name),
		Group:    config.EnvOr(prefix+"CONSUMER_GROUP", name+"-consumer"),
		Exchange: config.EnvOr(prefix+"EXCHANGE", name+"-exchange"),
		Queue:    config.EnvOr(prefix+"QUEUE", name+"-queue"),
	}
	switch c.Type {
	case "local", "redis":
	case "kafka":
		c.address = config.EnvOr("YUDAO_KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
	case "rabbitmq":
		c.address = config.EnvOr("YUDAO_RABBITMQ_URL", "amqp://guest:guest@localhost:5672/%2f")
	case "rocketmq":
		c.address = config.EnvOr("YUDAO_ROCKETMQ_NAME_SERVER", "127.0.0.1:9876")
	default:
		return Config{}, fmt.Errorf("%sTYPE 不支持该发送器", prefix)
	}
	return c, nil
}

// Bus 每个实例独立订阅，发布实例也通过订阅投递。
type Bus interface {
	Publish(*string, Push) error
	Close()
}

type transport struct {
	channel, typeID string
	send            func(context.Context, []byte, map[string]string) error
	close           func()
}

func (t *transport) Close() { t.close() }

func (t *transport) Publish(target *string, p Push) error {
	var message any = socketWire{nil, target, p}
	if t.channel == SSEChannel {
		message = sseWire{target, p}
	}
	body, err := web.Marshal(message)
	if err != nil {
		return err
	}
	headers := p.headers()
	if t.typeID != "" {
		headers["__TypeId__"] = t.typeID
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	return t.send(ctx, body, headers)
}

// receiver 的 tenant 是消息的租户头，没有这个头时为 nil。
type receiver func(body []byte, tenant *string)

// SubscribePush 等待发送器启动；连接错误不回显可能含凭据的地址。
func SubscribePush(ctx context.Context, client *redis.Client, c Config, channel string, deliver func(*string, Push)) (Bus, error) {
	if c.Type == "redis" {
		return SubscribeRedis(ctx, client, channel, deliver)
	}
	receive := func(body []byte, tenant *string) {
		target, p, err := parse(c.Type, channel, body, tenant)
		if err != nil {
			slog.Warn("忽略无效推送消息", "channel", channel)
			return
		}
		deliver(target, p)
	}
	t := &transport{channel: channel}
	var err error
	switch c.Type {
	case "rabbitmq":
		t.typeID = "cn.iocoder.yudao.framework.websocket.core.sender.rabbitmq.RabbitMQWebSocketMessage"
		err = t.rabbit(c, receive)
	case "kafka":
		t.typeID = "cn.iocoder.yudao.framework.websocket.core.sender.kafka.KafkaWebSocketMessage"
		err = t.kafka(ctx, c, receive)
	case "rocketmq":
		err = t.rocket(c, receive)
	default:
		return nil, fmt.Errorf("未知发送器")
	}
	if err != nil {
		return nil, fmt.Errorf("%s 推送订阅失败 (%T)", c.Type, err)
	}
	if channel == SSEChannel && t.typeID != "" {
		t.typeID = "cn.iocoder.yudao.framework.sse.core.message.SseMessage"
	}
	return t, nil
}
