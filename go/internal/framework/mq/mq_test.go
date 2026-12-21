package mq

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type smsSendMessage struct {
	LogID  int64
	Mobile string
}

type mailSendMessage struct{ LogID int64 }

type tenantKey struct{}

func TestPublishRoutesByTypeAsync(t *testing.T) {
	bus := NewLocal()
	var mu sync.Mutex
	got := map[string][]int64{}
	record := func(name string, id int64) {
		mu.Lock()
		defer mu.Unlock()
		got[name] = append(got[name], id)
	}
	release := make(chan struct{})
	Subscribe(bus, func(ctx context.Context, m smsSendMessage) {
		<-release
		if ctx.Value(tenantKey{}) != int64(1) || ctx.Err() != nil {
			t.Errorf("应保留发送方的值且不随发送方取消: %v %v", ctx.Value(tenantKey{}), ctx.Err())
		}
		record("sms-a", m.LogID)
	})
	Subscribe(bus, func(_ context.Context, m smsSendMessage) { record("sms-b", m.LogID) })
	Subscribe(bus, func(_ context.Context, m mailSendMessage) { record("mail", m.LogID) })

	ctx, cancel := context.WithCancel(context.WithValue(context.Background(), tenantKey{}, int64(1)))
	if n := Publish(ctx, bus, smsSendMessage{LogID: 7, Mobile: "138"}); n != 2 {
		t.Fatalf("应投递给 2 个短信消费者: %d", n)
	}
	cancel() // 发送方请求结束
	// 消费者阻塞时 Publish 已返回（@Async）；等待在截止时返回 false
	short, stop := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer stop()
	if bus.Wait(short) {
		t.Fatal("有在途消费时截止应返回 false")
	}
	close(release)
	if !bus.Wait(context.Background()) {
		t.Fatal("消费结束后应返回 true")
	}
	if len(got["sms-a"]) != 1 || len(got["sms-b"]) != 1 || len(got["mail"]) != 0 {
		t.Fatalf("按类型路由: %v", got)
	}
	if n := Publish(context.Background(), bus, 42); n != 0 {
		t.Fatalf("没有消费者应为 0: %d", n)
	}
}

func TestConsumerPanicIsolated(t *testing.T) {
	bus := NewLocal()
	var ok atomic.Int32
	Subscribe(bus, func(context.Context, mailSendMessage) { panic("boom") })
	Subscribe(bus, func(context.Context, mailSendMessage) { ok.Add(1) })
	Publish(context.Background(), bus, mailSendMessage{LogID: 1})
	if !bus.Wait(context.Background()) || ok.Load() != 1 {
		t.Fatalf("panic 不应影响其它消费者: %d", ok.Load())
	}
}

func TestWaitAfterExpiredThenPublishAgain(t *testing.T) {
	bus := NewLocal()
	var sent atomic.Int32
	Subscribe(bus, func(context.Context, smsSendMessage) { sent.Add(1) })
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	var wg sync.WaitGroup
	for range 8 {
		wg.Go(func() {
			for range 100 {
				Publish(context.Background(), bus, smsSendMessage{})
				bus.Wait(expired) // 截止已过：按此刻的在途数返回，不阻塞
			}
		})
	}
	wg.Wait()
	if !bus.Wait(context.Background()) || sent.Load() != 800 {
		t.Fatalf("全部消费: %d", sent.Load())
	}
}

// TestWaitSettledAcrossGenerations 同短信：等待开始时的那一批在 ctx 结束后、锁内判断之前归零且随即开始了新的一批，
// 这一次等待算已结束；新的一批在途时以它开始的等待仍为未结束，归零后为结束。
func TestWaitSettledAcrossGenerations(t *testing.T) {
	var f inflight
	f.add()
	f.mu.Lock()
	first := f.idle
	f.mu.Unlock()
	f.done()
	f.add()
	if !f.settled(first) {
		t.Fatal("等待的那一批已归零，之后开始的发送不应让它返回 false")
	}
	f.mu.Lock()
	second := f.idle
	f.mu.Unlock()
	if f.settled(second) {
		t.Fatal("新的一批仍在途")
	}
	f.done()
	if !f.settled(second) {
		t.Fatal("新的一批已归零")
	}
}
