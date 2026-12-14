package sms

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// TestAfterCommit 验证码提交后的发送：未取消时返回 send 的结果；请求取消时立即返回「已提交、后台继续」，send 拿到不会
// 被取消的 ctx 照常执行完、只执行一次，Wait 等它结束；send panic 时请求得到错误而不是一直等待；send 的错误与请求取消
// 几乎同时发生时，具体错误恰好由一方交出：要么返回给请求（不记 WARN），要么由后台记一条 WARN，不会两边都没有或都有。
func TestAfterCommit(t *testing.T) {
	t.Run("未取消返回原结果", func(t *testing.T) {
		logs := captureWarn(t)
		s := &Service{}
		want := errors.New("短信模板不存在")
		if err := s.afterCommit(context.Background(), "t", func(context.Context) error { return want }); err != want {
			t.Fatalf("err = %v, want %v", err, want)
		}
		if err := s.afterCommit(context.Background(), "t", func(context.Context) error { return nil }); err != nil {
			t.Fatalf("err = %v", err)
		}
		if logs.String() != "" {
			t.Fatalf("请求在途时错误交给调用方，不另记 WARN：%s", logs.String())
		}
	})

	t.Run("取消后照常执行一次", func(t *testing.T) {
		logs := captureWarn(t)
		s := &Service{}
		ctx, cancel := context.WithCancel(context.Background())
		started, release := make(chan struct{}), make(chan struct{})
		var calls, sendCtxErr atomic.Int32
		result := make(chan error, 1)
		go func() {
			result <- s.afterCommit(ctx, "t", func(sendCtx context.Context) error {
				calls.Add(1)
				close(started)
				<-release
				if sendCtx.Err() != nil {
					sendCtxErr.Add(1)
				}
				return nil
			})
		}()
		<-started
		cancel()
		select {
		case err := <-result:
			if !errors.Is(err, context.Canceled) || !errors.Is(err, errCommittedCanceled) {
				t.Fatalf("err = %v，应为已提交且包装 context.Canceled", err)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("请求取消后应立即返回")
		}
		waitCtx, stop := context.WithTimeout(context.Background(), 100*time.Millisecond)
		defer stop()
		if s.Wait(waitCtx) {
			t.Fatal("send 未结束时 Wait 不应返回 true")
		}
		close(release)
		if !s.Wait(context.Background()) {
			t.Fatal("Wait 应等到 send 结束")
		}
		if calls.Load() != 1 || sendCtxErr.Load() != 0 {
			t.Fatalf("calls = %d, send ctx 被取消 %d 次", calls.Load(), sendCtxErr.Load())
		}
		if logs.String() != "" {
			t.Fatalf("send 成功时不记 WARN：%s", logs.String())
		}
	})

	t.Run("取消后后台失败由后台记录", func(t *testing.T) {
		logs := captureWarn(t)
		s := &Service{}
		ctx, cancel := context.WithCancel(context.Background())
		cancel()
		release := make(chan struct{})
		var calls atomic.Int32
		err := s.afterCommit(ctx, "admin-sms-login", func(context.Context) error {
			calls.Add(1)
			<-release
			return errors.New("查询短信模板失败")
		})
		if !errors.Is(err, errCommittedCanceled) {
			t.Fatalf("err = %v", err)
		}
		close(release)
		s.Wait(context.Background())
		if calls.Load() != 1 || strings.Count(logs.String(), "查询短信模板失败") != 1 ||
			!strings.Contains(logs.String(), "templateCode=admin-sms-login") {
			t.Fatalf("calls = %d，日志：%s", calls.Load(), logs.String())
		}
	})

	t.Run("错误与取消同时发生只交出一次", func(t *testing.T) {
		logs := captureWarn(t)
		returned, background := 0, 0
		for i := 0; i < 500; i++ {
			logs.Reset()
			s := &Service{}
			ctx, cancel := context.WithCancel(context.Background())
			want := errors.New("写入短信日志失败")
			var calls atomic.Int32
			err := s.afterCommit(ctx, "t", func(context.Context) error {
				calls.Add(1)
				cancel() // 请求取消与 send 失败几乎同时
				return want
			})
			s.Wait(context.Background())
			warns, wantWarns := strings.Count(logs.String(), "写入短信日志失败"), 0
			switch {
			case err == want:
				returned++ // 返回给请求，由 HTTP 层记录，不另记 WARN
			case errors.Is(err, errCommittedCanceled):
				background++
				wantWarns = 1
			default:
				t.Fatalf("第 %d 次：err = %v", i, err)
			}
			if calls.Load() != 1 || warns != wantWarns {
				t.Fatalf("第 %d 次：err = %v，calls = %d，WARN %d 条：%s", i, err, calls.Load(), warns, logs.String())
			}
		}
		t.Logf("返回给请求 %d 次，后台记录 %d 次", returned, background)
	})

	t.Run("外部取消与失败竞争不丢错误", func(t *testing.T) {
		// 取消由另一个 goroutine 在 send 返回前后发出：修订前后台判断时请求尚未取消（不记日志），调用方随后选中取消
		// 分支返回 context.Canceled，具体错误两边都没有
		logs := captureWarn(t)
		for i := 0; i < 2000; i++ {
			logs.Reset()
			s := &Service{}
			ctx, cancel := context.WithCancel(context.Background())
			want := errors.New("写入短信日志失败")
			gate := make(chan struct{})
			go func() { <-gate; cancel() }()
			err := s.afterCommit(ctx, "t", func(context.Context) error {
				close(gate)
				return want
			})
			s.Wait(context.Background())
			cancel()
			warns := strings.Count(logs.String(), "写入短信日志失败")
			if (err == want && warns != 0) || (err != want && (!errors.Is(err, errCommittedCanceled) || warns != 1)) {
				t.Fatalf("第 %d 次：err = %v，WARN %d 条：%s", i, err, warns, logs.String())
			}
		}
	})

	t.Run("预算用完而没有在途发送不误报", func(t *testing.T) {
		// 停止时 HTTP 排空用完共用的 10 秒，Wait 拿到已结束的 ctx：修订前 select 随机选中 ctx，约一半返回 false
		s := &Service{}
		if err := s.afterCommit(context.Background(), "t", func(context.Context) error { return nil }); err != nil {
			t.Fatal(err)
		}
		s.Wait(context.Background()) // 交出结果之后后台 goroutine 还要收尾
		expired, cancel := context.WithCancel(context.Background())
		cancel()
		for i := 0; i < 1000; i++ {
			if !s.Wait(expired) {
				t.Fatalf("第 %d 次：没有在途发送时 Wait 应返回 true", i)
			}
		}
		release := make(chan struct{})
		s.runBackground(0, func() { <-release })
		if s.Wait(expired) {
			t.Fatal("仍有在途发送时 Wait 应返回 false")
		}
		close(release)
		if !s.Wait(context.Background()) {
			t.Fatal("Wait 应等到发送结束")
		}
	})

	t.Run("panic 返回错误", func(t *testing.T) {
		s := &Service{}
		err := s.afterCommit(context.Background(), "t", func(context.Context) error { panic("boom") })
		if err == nil {
			t.Fatal("panic 时应返回错误")
		}
		if !s.Wait(context.Background()) {
			t.Fatal("Wait 应返回 true")
		}
	})
}

// captureWarn 把默认 slog 换成只收 WARN 及以上的文本日志，测试结束后还原。
func captureWarn(t *testing.T) *lockedBuffer {
	buf := &lockedBuffer{}
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(buf, &slog.HandlerOptions{Level: slog.LevelWarn})))
	t.Cleanup(func() { slog.SetDefault(old) })
	return buf
}

type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

func (b *lockedBuffer) Reset() {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.buf.Reset()
}
