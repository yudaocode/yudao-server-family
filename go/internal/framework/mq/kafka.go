package mq

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"time"

	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kerr"
	"github.com/twmb/franz-go/pkg/kgo"
)

// waitEndOffsets 刚建好的主题可能还没传播到应答的节点，在启动时限内重试，不可重试的错误立即返回。
func waitEndOffsets(ctx context.Context, list func() (kadm.ListedOffsets, error)) (kadm.ListedOffsets, error) {
	for {
		ends, err := list()
		if err == nil {
			err = ends.Error()
		}
		if err == nil || !kerr.IsRetriable(err) {
			return ends, err
		}
		select {
		case <-ctx.Done():
			return nil, err
		case <-time.After(200 * time.Millisecond):
		}
	}
}

// 启动时固定每个分区的末端偏移，全实例独立读取，避免首次拉取前丢消息。
func (t *transport) kafka(ctx context.Context, c Config, receive receiver) error {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	client, err := kgo.NewClient(kgo.SeedBrokers(strings.Split(c.address, ",")...), kgo.ClientID(c.Group))
	if err != nil {
		return err
	}
	defer func() {
		if t.close == nil {
			client.Close()
		}
	}()
	admin := kadm.NewClient(client)
	// 主题已预建时不请求创建，账号可以没有建主题的权限。多实例同时创建时以先成功的为准。
	topics, err := admin.ListTopics(ctx, c.Topic)
	if err != nil {
		return err
	}
	if errors.Is(topics[c.Topic].Err, kerr.UnknownTopicOrPartition) {
		if _, err = admin.CreateTopic(ctx, 1, 1, nil, c.Topic); err != nil && !errors.Is(err, kerr.TopicAlreadyExists) {
			return err
		}
	}
	ends, err := waitEndOffsets(ctx, func() (kadm.ListedOffsets, error) { return admin.ListEndOffsets(ctx, c.Topic) })
	if err != nil {
		return err
	}
	offsets := map[int32]kgo.Offset{}
	for id, end := range ends[c.Topic] {
		offsets[id] = kgo.NewOffset().At(end.Offset)
	}
	if len(offsets) == 0 {
		return errors.New("Kafka 主题没有分区")
	}
	client.AddConsumePartitions(map[string]map[int32]kgo.Offset{c.Topic: offsets})
	go func() {
		for {
			batch := client.PollFetches(context.Background())
			if batch.IsClientClosed() {
				return
			}
			if err := batch.Err(); err != nil {
				slog.Warn("Kafka 拉取推送消息失败", "error", err)
			}
			batch.EachRecord(func(r *kgo.Record) {
				var tenant *string
				for _, h := range r.Headers {
					if h.Key == "tenant-id" {
						tenant = new(string(h.Value))
					}
				}
				receive(r.Value, tenant)
			})
		}
	}()
	t.send = func(ctx context.Context, b []byte, h map[string]string) error {
		r := &kgo.Record{Topic: c.Topic, Value: b}
		for k, v := range h {
			r.Headers = append(r.Headers, kgo.RecordHeader{Key: k, Value: []byte(v)})
		}
		// Java Kafka 发送器记录发送异常后返回。
		if err := client.ProduceSync(ctx, r).FirstErr(); err != nil {
			slog.Error("Kafka 发布推送消息失败", "error", err)
		}
		return nil
	}
	t.close = client.Close
	return nil
}
