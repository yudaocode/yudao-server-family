package mq

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kerr"
)

func TestWaitEndOffsets(t *testing.T) {
	for name, tc := range map[string]struct {
		replies []error
		want    error
	}{
		"传播后成功":   {[]error{kerr.UnknownTopicOrPartition, kerr.LeaderNotAvailable, nil}, nil},
		"没有权限不重试": {[]error{kerr.TopicAuthorizationFailed}, kerr.TopicAuthorizationFailed},
	} {
		t.Run(name, func(t *testing.T) {
			calls := 0
			_, err := waitEndOffsets(t.Context(), func() (kadm.ListedOffsets, error) {
				calls++
				return kadm.ListedOffsets{"t": {0: {Topic: "t", Err: tc.replies[calls-1]}}}, nil
			})
			if !errors.Is(err, tc.want) || calls != len(tc.replies) {
				t.Fatalf("查询 %d 次：%v", calls, err)
			}
		})
	}
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Millisecond)
	defer cancel()
	_, err := waitEndOffsets(ctx, func() (kadm.ListedOffsets, error) {
		return kadm.ListedOffsets{"t": {-1: {Topic: "t", Partition: -1, Err: kerr.UnknownTopicOrPartition}}}, nil
	})
	if !errors.Is(err, kerr.UnknownTopicOrPartition) {
		t.Fatalf("到时限应返回最后的错误：%v", err)
	}
}

// TestKafkaBroadcast 两个实例同时启动，随后的推送各收到一次。
// 只在设置 YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS 时运行。默认用不存在的主题，核对首次启动自动创建；
// 设置 YUDAO_TEST_KAFKA_TOPIC 时用预建主题，可配合禁止建主题的 ACL 核对不再请求创建。
func TestKafkaBroadcast(t *testing.T) {
	address := os.Getenv("YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS")
	if address == "" {
		t.Skip("未指定测试 Kafka")
	}
	topic := os.Getenv("YUDAO_TEST_KAFKA_TOPIC")
	if topic == "" {
		topic = fmt.Sprintf("go-broadcast-%d", time.Now().UnixNano())
	}
	c := Config{Type: "kafka", Topic: topic, Group: "go-broadcast", address: address}
	received := []chan string{make(chan string, 8), make(chan string, 8)}
	buses, errs := make([]Bus, 2), make([]error, 2)
	var starting sync.WaitGroup
	for i, inbox := range received {
		starting.Go(func() {
			buses[i], errs[i] = SubscribePush(t.Context(), nil, c, WebSocketChannel, func(_ *string, p Push) { inbox <- p.EventID })
		})
	}
	starting.Wait()
	for i, err := range errs {
		if err != nil {
			t.Fatalf("实例 %d 启动失败：%v", i, err)
		}
		defer buses[i].Close()
	}
	for i, bus := range buses {
		id := fmt.Sprintf("event-%d", i)
		if err := bus.Publish(nil, Push{MessageType: "a", EventID: id}); err != nil {
			t.Fatal(err)
		}
		for j, inbox := range received {
			select {
			case got := <-inbox:
				if got != id {
					t.Fatalf("实例 %d 收到 %s，期望 %s", j, got, id)
				}
			case <-time.After(20 * time.Second):
				t.Fatalf("实例 %d 没有收到 %s", j, id)
			}
		}
	}
	time.Sleep(time.Second)
	for i, inbox := range received {
		if len(inbox) != 0 {
			t.Fatalf("实例 %d 重复收到 %s", i, <-inbox)
		}
	}
}
