package web

import (
	"io"
	"net/http"
	"time"
)

// BodyReadIdleTimeout 读取请求体时每次等待数据的上限，对应 Spring Boot 内嵌 Tomcat 的 connectionTimeout
// 默认值（60 秒，按单次读取的空闲时间计算，不是整个请求体的总时长）。
const BodyReadIdleTimeout = 60 * time.Second

// WithBodyReadTimeout 给请求体的每次读取设置空闲超时：客户端持续发送时不受总时长限制，停顿超过 timeout
// 时本次读取失败。请求体读完（EOF）或出错后清除读取截止时间，处理器自身的执行时间不受影响，后续长连接
// （SSE/WebSocket）也不会被这里的截止时间切断。没有请求体的请求原样放行。
func WithBodyReadTimeout(next http.Handler, timeout time.Duration) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Body != nil && r.Body != http.NoBody {
			r.Body = &idleTimeoutBody{
				body:       r.Body,
				controller: http.NewResponseController(w),
				timeout:    timeout,
			}
		}
		next.ServeHTTP(w, r)
	})
}

type idleTimeoutBody struct {
	body       io.ReadCloser
	controller *http.ResponseController
	timeout    time.Duration
	finished   bool
}

func (b *idleTimeoutBody) Read(p []byte) (int, error) {
	if b.finished {
		return b.body.Read(p)
	}
	_ = b.controller.SetReadDeadline(time.Now().Add(b.timeout))
	n, err := b.body.Read(p)
	if err != nil {
		b.finished = true
		// 清除截止时间：服务端读完请求体后会在后台继续读连接，不能让它在处理器执行期间超时
		_ = b.controller.SetReadDeadline(time.Time{})
	}
	return n, err
}

func (b *idleTimeoutBody) Close() error {
	if !b.finished {
		b.finished = true
		_ = b.controller.SetReadDeadline(time.Time{})
	}
	return b.body.Close()
}
