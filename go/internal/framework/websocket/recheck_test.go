package websocket

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

// 复核（家族差异）：建连令牌失效的会话移出索引、以 4401 TOKEN_INVALID 关闭，其它会话照常；复核出错的保留；复核的是
// 建连时的令牌（查询参数与请求头）。
func TestRecheckClosesInvalidToken(t *testing.T) {
	server := newTestServer(t)
	a := server.dial(t, "token=a1")
	b := server.dial(t, "token=a2")
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 2 })
	var mu sync.Mutex
	valid := map[string]bool{"a1": true, "a2": true}
	failing := false
	var seen []string
	check := func(_ context.Context, token string) (bool, error) {
		mu.Lock()
		defer mu.Unlock()
		seen = append(seen, token)
		if failing {
			return false, errors.New("数据库不可用")
		}
		return valid[token], nil
	}
	server.handler.Recheck(context.Background(), check)
	if len(server.handler.manager.all()) != 2 || len(seen) != 2 {
		t.Fatalf("令牌都有效时不应关闭：会话 %d，复核 %v", len(server.handler.manager.all()), seen)
	}
	// 复核出错：保留
	mu.Lock()
	valid["a1"], failing = false, true
	mu.Unlock()
	server.handler.Recheck(context.Background(), check)
	if len(server.handler.manager.all()) != 2 {
		t.Fatal("复核出错时应保留连接")
	}
	mu.Lock()
	failing = false
	mu.Unlock()
	server.handler.Recheck(context.Background(), check)
	closeErr := readClose(t, a)
	if closeErr.Code != CloseTokenInvalid || closeErr.Text != ReasonTokenInvalid {
		t.Fatalf("关闭帧 %d %q", closeErr.Code, closeErr.Text)
	}
	if sessions := server.handler.manager.all(); len(sessions) != 1 || sessions[0].token != "a2" {
		t.Fatalf("剩余会话 %v", sessions)
	}
	b.send(t, websocket.TextMessage, []byte("ping"))
	if got := read(t, b); got != "pong" {
		t.Fatalf("其它会话应照常：%s", got)
	}
}

// StartRecheck 按间隔复核，Shutdown 停止循环（之后不再复核）。
func TestStartRecheckLoopStopsOnShutdown(t *testing.T) {
	server := newTestServer(t)
	a := server.dial(t, "token=a1")
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 1 })
	var mu sync.Mutex
	rounds := 0
	server.handler.StartRecheck(20*time.Millisecond, func(context.Context, string) (bool, error) {
		mu.Lock()
		defer mu.Unlock()
		rounds++
		return rounds < 3, nil
	})
	if closeErr := readClose(t, a); closeErr.Code != CloseTokenInvalid {
		t.Fatalf("关闭码 %d", closeErr.Code)
	}
	server.handler.Shutdown()
	mu.Lock()
	after := rounds
	mu.Unlock()
	time.Sleep(80 * time.Millisecond)
	mu.Lock()
	defer mu.Unlock()
	if rounds != after {
		t.Fatalf("Shutdown 之后仍在复核：%d → %d", after, rounds)
	}
}
