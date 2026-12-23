package mq

import (
	"context"
	"strings"
	"time"

	"github.com/apache/rocketmq-client-go/v2"
	"github.com/apache/rocketmq-client-go/v2/consumer"
	"github.com/apache/rocketmq-client-go/v2/primitive"
	"github.com/apache/rocketmq-client-go/v2/producer"
	"github.com/google/uuid"
)

func (t *transport) rocket(c Config, receive receiver) error {
	names := primitive.NamesrvAddr(strings.Split(c.address, ";"))
	id := uuid.NewString()
	pub, err := rocketmq.NewProducer(producer.WithNameServer(names), producer.WithInstanceName(id), producer.WithGroupName(c.Group+"-producer"))
	if err != nil {
		return err
	}
	sub, err := rocketmq.NewPushConsumer(consumer.WithNameServer(names), consumer.WithInstance(id+"-consumer"), consumer.WithGroupName(c.Group), consumer.WithConsumerModel(consumer.BroadCasting))
	if err != nil {
		return err
	}
	err = sub.Subscribe(c.Topic, consumer.MessageSelector{}, func(_ context.Context, msgs ...*primitive.MessageExt) (consumer.ConsumeResult, error) {
		for _, m := range msgs {
			receive(m.Body, new(m.GetProperty("tenant-id")))
		}
		return consumer.ConsumeSuccess, nil
	})
	if err != nil {
		return err
	}
	if err = pub.Start(); err != nil {
		return err
	}
	if err = sub.Start(); err != nil {
		_ = pub.Shutdown()
		return err
	}
	t.send = func(ctx context.Context, b []byte, h map[string]string) error {
		ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		m := primitive.NewMessage(c.Topic, b)
		for k, v := range h {
			m.WithProperty(k, v)
		}
		_, err := pub.SendSync(ctx, m)
		return err
	}
	t.close = func() { _ = sub.Shutdown(); _ = pub.Shutdown() }
	return nil
}
