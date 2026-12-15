package mail

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"yudao-server-family/go/internal/system/model"
)

// TestSMTPAccountOfDefaults Hutool MailAccount#defaultIfEmpty：用户名、主机按 StrUtil.isBlank 判空后回退到发件邮箱
// （用户名的回退经 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑，output/go/mail-smtp-probe 的 blank_user）。
func TestSMTPAccountOfDefaults(t *testing.T) {
	account := &model.MailAccount{Mail: "sender@example.com", Username: " \u3000", Password: "p", Host: "\u00a0", Port: 25, Timeout: 100}
	got := smtpAccountOf(account)
	if got.Username != "sender@example.com" || got.Host != "smtp.example.com" || got.Password != "p" || got.Port != 25 ||
		got.TimeoutMillis != 100 {
		t.Fatalf("%+v", got)
	}
	account.Username, account.Host = "u\u200b", "mail.example.com"
	if got := smtpAccountOf(account); got.Username != "u\u200b" || got.Host != "mail.example.com" {
		t.Fatalf("%+v", got)
	}
}

// TestWaitExpiredWithoutPending 停止时共用的预算已被 HTTP 排空用完（ctx 已结束）而没有在途的发送：Wait 返回 true，
// 不误报「仍有邮件在后台发送」，也不取消之后的发送。修订前 select 随机选中已结束的 ctx，约一半返回 false。
func TestWaitExpiredWithoutPending(t *testing.T) {
	s := NewService(nil, Config{})
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	for i := 0; i < 1000; i++ {
		if !s.Wait(expired) {
			t.Fatalf("第 %d 次：没有在途发送时 Wait 应返回 true", i)
		}
	}
	if s.stopped.Err() != nil {
		t.Fatal("没有在途发送时不应取消后台发送")
	}
}

// TestBackgroundRecoversAndStops 后台发送 panic 不影响进程、Wait 照常返回；停止服务时取消仍在进行的发送。
func TestBackgroundRecoversAndStops(t *testing.T) {
	s := NewService(nil, Config{})
	s.background(context.Background(), 1, func(context.Context) { panic("boom") })
	waitCtx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if !s.Wait(waitCtx) {
		t.Fatal("panic 之后 Wait 应结束")
	}

	requestCtx, requestCancel := context.WithCancel(context.Background())
	canceled := make(chan bool, 1)
	s.background(requestCtx, 2, func(ctx context.Context) {
		requestCancel() // 请求结束不影响后台发送
		if ctx.Err() != nil {
			canceled <- false
			return
		}
		select {
		case <-ctx.Done():
			canceled <- true
		case <-time.After(5 * time.Second):
			canceled <- false
		}
	})
	stopCtx, stopCancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer stopCancel()
	start := time.Now()
	if s.Wait(stopCtx) {
		t.Fatal("停止时仍有发送，Wait 应返回 false")
	}
	if !<-canceled || time.Since(start) > 2*time.Second {
		t.Fatalf("停止服务没有取消后台发送，用时 %v", time.Since(start))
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

// TestWaitWhileSending 停机时 HTTP 排空超时，仍在执行的请求在 Wait 期间与之后继续发起后台发送（测试也会复用同一个
// Service）：没有在途时已过截止的 Wait 返回 true、不取消之后的发送；发送与 Wait 交错时不留下等待的协程（-race 下运行，
// 修订前 Wait 另起的 WaitGroup.Wait 协程与之后从零开始的 Add 构成数据竞争）。
func TestWaitWhileSending(t *testing.T) {
	s := NewService(nil, Config{})
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	var senders sync.WaitGroup
	var sent atomic.Int64
	for g := 0; g < 8; g++ {
		senders.Add(1)
		go func() {
			defer senders.Done()
			for i := 0; i < 200; i++ {
				s.background(context.Background(), int64(i), func(ctx context.Context) {
					if ctx.Err() == nil {
						sent.Add(1)
					}
				})
				s.sending.wait(expired) // 截止已过：按此刻的在途数返回，不阻塞
				s.Wait(context.Background())
			}
		}()
	}
	senders.Wait()
	if !s.Wait(expired) || sent.Load() != 8*200 || s.stopped.Err() != nil {
		t.Fatalf("发送 %d 次，应为 %d；stopped = %v", sent.Load(), 8*200, s.stopped.Err())
	}
}
