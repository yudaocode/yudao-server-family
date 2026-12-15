package mail

import (
	"context"
	"errors"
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

// TestWaitExpiredAcrossGenerations 经公开的 Wait 与真实的 background 固定 9e9c27e 复核要求的交错（同短信）：期限在调用
// 前已过、等待开始时那一批仍在途，在 ctx 分支与锁内判断之间（expired 钩子）切换批次。邮件的 Wait 返回 false 时取消
// 全部在途发送（含并入同一批的新发送），返回 true 时不取消：那一批归零后新开始的一批照常发送。
func TestWaitExpiredAcrossGenerations(t *testing.T) {
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	cases := []struct {
		name string
		// between 在两步之间执行：finishOld 让等待开始时就在途的那次发送结束（计数随之减一），start 再发起一次发送
		between  func(finishOld, start func())
		want     bool
		startNew bool
	}{
		{"那一批仍在途", func(_, _ func()) {}, false, false},
		{"那一批已归零", func(finishOld, _ func()) { finishOld() }, true, false},
		{"那一批归零后新的一批开始", func(finishOld, start func()) { finishOld(); start() }, true, true},
		{"新发送并入那一批后旧发送才结束", func(finishOld, start func()) { start(); finishOld() }, false, true},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			s := NewService(nil, Config{})
			releaseOld, releaseNew := make(chan struct{}), make(chan struct{})
			newResult := make(chan error, 1)
			s.background(context.Background(), 1, func(ctx context.Context) {
				select {
				case <-releaseOld:
				case <-ctx.Done():
				}
			})
			oldReleased := false
			finishOld := func() {
				oldReleased = true
				before := inflightCount(&s.sending)
				close(releaseOld)
				waitInflightCount(t, &s.sending, before-1)
			}
			start := func() {
				s.background(context.Background(), 2, func(ctx context.Context) {
					select {
					case <-releaseNew:
					case <-ctx.Done():
					}
					newResult <- ctx.Err()
				})
			}
			calls := 0
			s.sending.expired = func() {
				calls++
				if calls == 1 {
					c.between(finishOld, start)
				}
			}
			if got := s.Wait(expired); got != c.want {
				t.Fatalf("Wait = %v，应为 %v", got, c.want)
			}
			if calls != 1 {
				t.Fatalf("应恰好经过一次 ctx 分支，实际 %d 次", calls)
			}
			s.sending.expired = nil
			if c.want {
				if s.stopped.Err() != nil {
					t.Fatal("Wait 返回 true 时不应取消后台发送")
				}
			} else if s.stopped.Err() == nil || inflightCount(&s.sending) != 0 {
				t.Fatalf("Wait 返回 false 时应取消在途发送并在宽限内等它们结束：stopped = %v，在途 %d",
					s.stopped.Err(), inflightCount(&s.sending))
			}
			if !oldReleased {
				close(releaseOld)
			}
			close(releaseNew)
			if c.startNew {
				err := <-newResult
				if c.want && err != nil {
					t.Fatalf("那一批归零后开始的发送不应被取消：%v", err)
				}
				if !c.want && !errors.Is(err, context.Canceled) {
					t.Fatalf("并入同一批的发送应随 Wait 返回 false 取消：%v", err)
				}
			}
			if !s.Wait(context.Background()) || inflightCount(&s.sending) != 0 {
				t.Fatal("全部发送结束后 Wait 应返回 true")
			}
		})
	}
}

func inflightCount(f *inflight) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.count
}

// waitInflightCount 等在途数降到 n：发送协程在 send 返回之后才 done。10 秒内没到即失败（不无限等下去）。
func waitInflightCount(t *testing.T, f *inflight, n int) {
	t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for got := inflightCount(f); got != n; got = inflightCount(f) {
		if time.Now().After(deadline) {
			t.Fatalf("10 秒内在途数没有降到 %d，仍为 %d", n, got)
		}
		time.Sleep(time.Millisecond)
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
