package web

import (
	"bufio"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// rawConn 直连测试服务，按原始字节发请求、按 HTTP 读响应。
type rawConn struct {
	t      *testing.T
	conn   net.Conn
	reader *bufio.Reader
}

func dialRaw(t *testing.T, server *httptest.Server) *rawConn {
	t.Helper()
	conn, err := net.Dial("tcp", server.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	return &rawConn{t: t, conn: conn, reader: bufio.NewReader(conn)}
}

func (c *rawConn) send(raw string) {
	c.t.Helper()
	if _, err := io.WriteString(c.conn, raw); err != nil {
		c.t.Fatal(err)
	}
}

// response 在 within 内读到一个完整响应，返回响应与正文。
func (c *rawConn) response(within time.Duration) (*http.Response, string) {
	c.t.Helper()
	_ = c.conn.SetReadDeadline(time.Now().Add(within))
	response, err := http.ReadResponse(c.reader, nil)
	if err != nil {
		c.t.Fatalf("%s 内没有读到响应: %v", within, err)
	}
	body, err := io.ReadAll(response.Body)
	if err != nil {
		c.t.Fatalf("读响应正文失败: %v", err)
	}
	return response, string(body)
}

// closedWithin 连接在 within 内被服务端关闭（读到 EOF）。
func (c *rawConn) closedWithin(within time.Duration) bool {
	_ = c.conn.SetReadDeadline(time.Now().Add(within))
	_, err := c.reader.ReadByte()
	return err == io.EOF
}

// TestBodyReadTimeoutEarlyReturn 处理器不读请求体就返回时，net/http 直接关闭原始请求体并读掉剩余部分；
// 这条路径不经过包装，读取同样要受空闲超时约束，而正常发完请求体的长连接照常复用。
func TestBodyReadTimeoutEarlyReturn(t *testing.T) {
	const timeout = 200 * time.Millisecond
	// 读取失败后有没有再续期只能靠用时分辨：续期会多等一个空闲周期。周期取长一些，不把高负载时的调度延迟当成续期
	const failTimeout = 2 * time.Second
	closeReturned := make(chan time.Duration, 1)
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/readfail", "/readfail-close":
			// 请求体停顿到超时，读取失败；之后关闭或返回都不能再续一个空闲周期
			if _, err := io.ReadAll(r.Body); err == nil {
				_, _ = io.WriteString(w, "unexpected")
				return
			}
			if r.URL.Path == "/readfail-close" {
				start := time.Now()
				_ = r.Body.Close()
				closeReturned <- time.Since(start)
			}
			_, _ = io.WriteString(w, "failed")
			return
		case "/close":
			// 处理器主动关闭请求体：包装的 Close 不能先清除截止时间再读剩余部分
			start := time.Now()
			_ = r.Body.Close()
			closeReturned <- time.Since(start)
		case "/stream":
			// 没有请求体的长响应（SSE 一类）：不设读截止时间，持续时间超过 timeout 也不被切断
			for i := 0; i < 4; i++ {
				_, _ = io.WriteString(w, "tick\n")
				w.(http.Flusher).Flush()
				time.Sleep(timeout)
			}
			return
		}
		_, _ = io.WriteString(w, "early")
	})
	start := func(timeout time.Duration) *httptest.Server {
		server := httptest.NewUnstartedServer(WithBodyReadTimeout(handler, timeout))
		server.Config.ReadHeaderTimeout = 10 * time.Second
		server.Config.IdleTimeout = 10 * time.Second
		server.Start()
		t.Cleanup(server.Close)
		return server
	}
	server, failServer := start(timeout), start(failTimeout)

	t.Run("提前返回且请求体停顿", func(t *testing.T) {
		conn := dialRaw(t, server)
		conn.send("POST /early HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n\r\nabc")
		response, body := conn.response(10 * timeout)
		if body != "early" {
			t.Fatalf("正文 = %q", body)
		}
		if !response.Close {
			t.Fatal("剩余请求体读取超时后应关闭连接")
		}
		if !conn.closedWithin(10 * timeout) {
			t.Fatal("连接没有被关闭")
		}
	})

	t.Run("提前返回且请求体完整时复用连接", func(t *testing.T) {
		conn := dialRaw(t, server)
		for i := 0; i < 2; i++ {
			conn.send("POST /early HTTP/1.1\r\nHost: x\r\nContent-Length: 3\r\n\r\nabc")
			response, body := conn.response(10 * timeout)
			if body != "early" || response.Close {
				t.Fatalf("第 %d 次: 正文 %q，关闭连接 %v", i+1, body, response.Close)
			}
		}
	})

	t.Run("处理器主动关闭停顿的请求体", func(t *testing.T) {
		conn := dialRaw(t, server)
		conn.send("POST /close HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n\r\nabc")
		select {
		case elapsed := <-closeReturned:
			if elapsed > 5*timeout {
				t.Fatalf("Close 用了 %s", elapsed)
			}
		case <-time.After(10 * timeout):
			t.Fatal("Close 读剩余请求体没有超时")
		}
		if response, _ := conn.response(10 * timeout); !response.Close {
			t.Fatal("请求体没读完，应关闭连接")
		}
	})

	t.Run("读取超时后返回不再续期", func(t *testing.T) {
		conn := dialRaw(t, failServer)
		start := time.Now()
		conn.send("POST /readfail HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n\r\nabc")
		response, body := conn.response(10 * failTimeout)
		// 读取在约 failTimeout 时失败；处理器返回后若再续期，服务端读剩余部分还要再等一个 failTimeout
		if elapsed := time.Since(start); body != "failed" || elapsed > failTimeout*3/2 {
			t.Fatalf("正文 %q，用时 %s", body, elapsed)
		}
		if !response.Close {
			t.Fatal("请求体读取失败后应关闭连接")
		}
	})

	t.Run("读取超时后关闭不再续期", func(t *testing.T) {
		conn := dialRaw(t, failServer)
		conn.send("POST /readfail-close HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n\r\nabc")
		select {
		case elapsed := <-closeReturned:
			if elapsed > failTimeout/2 {
				t.Fatalf("读取失败后 Close 用了 %s", elapsed)
			}
		case <-time.After(10 * failTimeout):
			t.Fatal("Close 没有返回")
		}
		if response, body := conn.response(10 * failTimeout); body != "failed" || !response.Close {
			t.Fatalf("正文 %q，关闭连接 %v", body, response.Close)
		}
	})

	t.Run("没有请求体的长响应不受影响", func(t *testing.T) {
		conn := dialRaw(t, server)
		conn.send("GET /stream HTTP/1.1\r\nHost: x\r\n\r\n")
		response, body := conn.response(20 * timeout)
		if strings.Count(body, "tick") != 4 || response.Close {
			t.Fatalf("正文 %q，关闭连接 %v", body, response.Close)
		}
		// 长连接照常复用
		conn.send("POST /early HTTP/1.1\r\nHost: x\r\nContent-Length: 1\r\n\r\nx")
		if _, body := conn.response(10 * timeout); body != "early" {
			t.Fatalf("复用连接的正文 = %q", body)
		}
	})
}
