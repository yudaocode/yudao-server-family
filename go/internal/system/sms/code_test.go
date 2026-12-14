package sms

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

// TestAfterCommit 验证码提交后的发送：未取消时返回 send 的结果；请求取消时立即返回取消原因，send 拿到不会被取消的
// ctx 照常执行完、只执行一次，Wait 等它结束；send panic 时请求得到错误而不是一直等待。
func TestAfterCommit(t *testing.T) {
	t.Run("未取消返回原结果", func(t *testing.T) {
		s := &Service{}
		want := errors.New("短信模板不存在")
		if err := s.afterCommit(context.Background(), func(context.Context) error { return want }); err != want {
			t.Fatalf("err = %v, want %v", err, want)
		}
		if err := s.afterCommit(context.Background(), func(context.Context) error { return nil }); err != nil {
			t.Fatalf("err = %v", err)
		}
	})

	t.Run("取消后照常执行一次", func(t *testing.T) {
		s := &Service{}
		ctx, cancel := context.WithCancel(context.Background())
		started, release := make(chan struct{}), make(chan struct{})
		var calls, sendCtxErr atomic.Int32
		result := make(chan error, 1)
		go func() {
			result <- s.afterCommit(ctx, func(sendCtx context.Context) error {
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
			if !errors.Is(err, context.Canceled) {
				t.Fatalf("err = %v, want context.Canceled", err)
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
	})

	t.Run("panic 返回错误", func(t *testing.T) {
		s := &Service{}
		err := s.afterCommit(context.Background(), func(context.Context) error { panic("boom") })
		if err == nil {
			t.Fatal("panic 时应返回错误")
		}
		if !s.Wait(context.Background()) {
			t.Fatal("Wait 应返回 true")
		}
	})
}
