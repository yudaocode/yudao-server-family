package app

import (
	"testing"
	"time"
)

// 复核间隔：默认 25 秒；YUDAO_PUSH_RECHECK_INTERVAL 同时设两种连接，YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL 设置时
// WebSocket 以它为准；不合法或小于 1 毫秒时报错。
func TestLoadPushRecheck(t *testing.T) {
	for _, c := range []struct {
		push, ws  string
		websocket time.Duration
		sse       time.Duration
		fail      bool
	}{
		{"", "", 25 * time.Second, 25 * time.Second, false},
		{"1s", "", time.Second, time.Second, false},
		{"1500", "", 1500 * time.Millisecond, 1500 * time.Millisecond, false},
		{"2s", "500ms", 500 * time.Millisecond, 2 * time.Second, false},
		{"", "3s", 3 * time.Second, 25 * time.Second, false},
		{"0", "", 0, 0, true},
		{"x", "", 0, 0, true},
		{"", "-1s", 0, 0, true},
	} {
		t.Setenv(envPushRecheck, c.push)
		t.Setenv(envWsCredentialCk, c.ws)
		got, err := loadPushRecheck()
		if c.fail {
			if err == nil {
				t.Errorf("%q/%q 应报错", c.push, c.ws)
			}
			continue
		}
		if err != nil || got.WebSocket != c.websocket || got.SSE != c.sse {
			t.Errorf("%q/%q：%+v %v", c.push, c.ws, got, err)
		}
	}
}
