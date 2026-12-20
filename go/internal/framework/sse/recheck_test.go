package sse

import (
	"context"
	"errors"
	"testing"
	"time"
)

// 复核（家族差异）：建连令牌（Authorization 头）失效的连接发 close TOKEN_INVALID 后结束，其它连接照常；复核出错的
// 保留。复核与心跳是两个定时器（心跳间隔一小时，不影响）。
func TestRecheckClosesInvalidToken(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)
	a1 := s.connect(t, "a1", "")
	connectedID(t, a1)
	a2 := s.connect(t, "a2", "")
	a2ID := connectedID(t, a2)
	if len(s.manager.all()) != 2 {
		t.Fatalf("连接数 %d", len(s.manager.all()))
	}
	var seen []string
	s.handler.Recheck(context.Background(), func(_ context.Context, token string) (bool, error) {
		seen = append(seen, token)
		return false, errors.New("Redis 不可用")
	})
	if len(s.manager.all()) != 2 || len(seen) != 2 {
		t.Fatalf("复核出错时应保留：连接 %d，复核 %v", len(s.manager.all()), seen)
	}
	s.handler.Recheck(context.Background(), func(_ context.Context, token string) (bool, error) {
		return token != "a1", nil
	})
	want := "event:close\ndata:{\"reason\":\"TOKEN_INVALID\",\"reconnect\":false,\"message\":\"访问令牌已失效，请重新登录\"}\n\n"
	if frame := a1.next(t); frame != want {
		t.Fatalf("close 事件 %q", frame)
	}
	a1.expectEnd(t)
	if list := s.manager.all(); len(list) != 1 || list[0].id != a2ID {
		t.Fatalf("剩余连接 %v", list)
	}
}

// StartRecheck 按间隔复核，Shutdown 停止。
func TestStartRecheckLoop(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)
	a1 := s.connect(t, "a1", "")
	connectedID(t, a1)
	s.handler.StartRecheck(20*time.Millisecond, func(context.Context, string) (bool, error) { return false, nil })
	if frame := a1.next(t); frame[:12] != "event:close\n" {
		t.Fatalf("应收到 close：%q", frame)
	}
	a1.expectEnd(t)
}
