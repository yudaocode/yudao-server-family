package mail

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/mq"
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
	account.Port = -1
	if got := smtpAccountOf(account).Port; got != 25 {
		t.Errorf("端口 -1 应改用 25，得到 %d", got)
	}
	account.SslEnable = true
	if got := smtpAccountOf(account).Port; got != 465 {
		t.Errorf("开启 SSL 时端口 -1 应改用 465，得到 %d", got)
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

// 用可控的事件监听器验证邮件服务的停机时序，不连接 SMTP。
func newTestSender() *Service {
	s := NewService(nil, Config{})
	mq.Subscribe(s.events, func(ctx context.Context, send func(context.Context)) {
		ctx, cancel := s.sendContext(ctx)
		defer cancel()
		send(ctx)
	})
	return s
}

// TestBackgroundRecoversAndStops 后台发送 panic 不影响进程、Wait 照常返回；停止服务时取消仍在进行的发送。
func TestBackgroundRecoversAndStops(t *testing.T) {
	s := newTestSender()
	mq.Publish(context.Background(), s.events, func(context.Context) { panic("boom") })
	waitCtx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if !s.Wait(waitCtx) {
		t.Fatal("panic 之后 Wait 应结束")
	}

	requestCtx, requestCancel := context.WithCancel(context.Background())
	canceled := make(chan bool, 1)
	mq.Publish(requestCtx, s.events, func(ctx context.Context) {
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

// 在 Wait 已记录在途批次、即将检查取消信号时切换批次。
type waitContext struct {
	context.Context
	beforeDone func()
}

func (c waitContext) Done() <-chan struct{} {
	c.beforeDone()
	return c.Context.Done()
}

// TestWaitExpiredAcrossGenerations 等待开始时的那一批已归零后，新发起的发送不应被取消。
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
			s := newTestSender()
			releaseOld, releaseNew := make(chan struct{}), make(chan struct{})
			newResult := make(chan error, 1)
			mq.Publish(context.Background(), s.events, func(ctx context.Context) {
				select {
				case <-releaseOld:
				case <-ctx.Done():
				}
			})
			oldReleased, started := false, false
			finishOld := func() {
				oldReleased = true
				close(releaseOld)
				if !started {
					ctx, stop := context.WithTimeout(context.Background(), time.Second)
					defer stop()
					if !s.events.Wait(ctx) {
						t.Fatal("原有发送应已结束")
					}
				}
			}
			start := func() {
				started = true
				mq.Publish(context.Background(), s.events, func(ctx context.Context) {
					select {
					case <-releaseNew:
					case <-ctx.Done():
					}
					newResult <- ctx.Err()
				})
			}
			wait := waitContext{expired, func() { c.between(finishOld, start) }}
			if got := s.Wait(wait); got != c.want {
				t.Fatalf("Wait = %v，应为 %v", got, c.want)
			}
			if c.want {
				if s.stopped.Err() != nil {
					t.Fatal("Wait 返回 true 时不应取消后台发送")
				}
			} else if s.stopped.Err() == nil || !s.events.Wait(expired) {
				t.Fatalf("Wait 返回 false 时应取消在途发送并在宽限内等它们结束：stopped = %v", s.stopped.Err())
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
			if !s.Wait(context.Background()) || !s.events.Wait(expired) {
				t.Fatal("全部发送结束后 Wait 应返回 true")
			}
		})
	}
}

// TestWaitWhileSending 停机时 HTTP 排空超时，仍在执行的请求在 Wait 期间与之后继续发起后台发送（测试也会复用同一个
// Service）：没有在途时已过截止的 Wait 返回 true、不取消之后的发送；发送与 Wait 交错时不留下等待的协程（-race 下运行，
// 修订前 Wait 另起的 WaitGroup.Wait 协程与之后从零开始的 Add 构成数据竞争）。
func TestWaitWhileSending(t *testing.T) {
	s := newTestSender()
	expired, cancel := context.WithCancel(context.Background())
	cancel()
	var senders sync.WaitGroup
	var sent atomic.Int64
	for g := 0; g < 8; g++ {
		senders.Add(1)
		go func() {
			defer senders.Done()
			for i := 0; i < 200; i++ {
				mq.Publish(context.Background(), s.events, func(ctx context.Context) {
					if ctx.Err() == nil {
						sent.Add(1)
					}
				})
				s.events.Wait(expired) // 截止已过：按此刻的在途数返回，不阻塞
				s.Wait(context.Background())
			}
		}()
	}
	senders.Wait()
	if !s.Wait(expired) || sent.Load() != 8*200 || s.stopped.Err() != nil {
		t.Fatalf("发送 %d 次，应为 %d；stopped = %v", sent.Load(), 8*200, s.stopped.Err())
	}
}

// 启用的模板里有 params 畸形的行时，精简列表按系统异常（Java 实跑：output/opus56-go/bus-probe）。
func TestMailTemplateListRejectsBadParams(t *testing.T) {
	for params, ok := range map[string]bool{`["a"]`: true, `[{}]`: false} {
		gdb := dbtest.WithIDs(t, 1)
		if err := gdb.Callback().Query().After("gorm:query").Register("params", func(tx *gorm.DB) {
			(*tx.Statement.Dest.(*[]model.MailTemplate))[0].Params = &params
		}); err != nil {
			t.Fatal(err)
		}
		rows, err := (&Service{db: gdb}).GetMailTemplateListByStatus(context.Background(), 0)
		if (err == nil) != ok || ok && len(rows) != 1 {
			t.Errorf("params=%s 得到 %d 行，%v", params, len(rows), err)
		}
	}
}
