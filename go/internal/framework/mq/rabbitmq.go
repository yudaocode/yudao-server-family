package mq

import (
	"context"
	"errors"
	"fmt"
	"math"
	"time"

	"github.com/google/uuid"
	amqp "github.com/rabbitmq/amqp091-go"
)

// SDK 默认重试 5 次后永久关闭连接。服务运行期间一直重试，Close 会中断等待。
func rabbitRecovery() *amqp.Recovery {
	return &amqp.Recovery{ReconnectionConfig: &amqp.ReconnectionConfig{MaxRetryCount: math.MaxInt, RetryInterval: time.Second}}
}

// 每个实例独占一个自动删除的队列；连接恢复时由 SDK 重新声明拓扑和消费者。
func (t *transport) rabbit(c Config, receive receiver) error {
	conn, err := amqp.DialConfig(c.address, amqp.Config{Recovery: rabbitRecovery()})
	if err != nil {
		return err
	}
	defer func() {
		if t.close == nil {
			_ = conn.Close()
		}
	}()
	ch, err := conn.Channel()
	if err != nil {
		return err
	}
	if err = ch.ExchangeDeclare(c.Exchange, "topic", true, false, false, false, nil); err != nil {
		return err
	}
	q, err := ch.QueueDeclare(c.Queue+"-"+uuid.NewString(), true, true, false, false, nil)
	if err != nil {
		return err
	}
	if err = ch.QueueBind(q.Name, "", c.Exchange, false, nil); err != nil {
		return err
	}
	if err = ch.Confirm(false); err != nil {
		return err
	}
	msgs, err := ch.Consume(q.Name, "", false, false, false, false, nil)
	if err != nil {
		return err
	}
	go func() {
		for m := range msgs {
			var tenant *string
			if value, ok := m.Headers["tenant-id"]; ok {
				tenant = new(fmt.Sprint(value))
			}
			receive(m.Body, tenant)
			_ = m.Ack(false)
		}
	}()
	t.send = func(ctx context.Context, b []byte, h map[string]string) error {
		headers := amqp.Table{}
		for k, v := range h {
			headers[k] = v
		}
		ack, err := ch.PublishWithDeferredConfirmWithContext(ctx, c.Exchange, "", false, false, amqp.Publishing{Body: b, Headers: headers, ContentType: "application/json", DeliveryMode: amqp.Persistent})
		if err != nil {
			return err
		}
		ok, err := ack.WaitContext(ctx)
		if !ok && err == nil {
			return errors.New("RabbitMQ 拒绝消息")
		}
		return err
	}
	t.close = func() { _ = conn.Close() }
	return nil
}
