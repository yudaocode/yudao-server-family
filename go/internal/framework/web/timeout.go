package web

import (
	"errors"
	"io"
	"net/http"
	"time"
)

// BodyReadIdleTimeout 读取请求体时每次等待数据的上限，对应 Spring Boot 内嵌 Tomcat 的 connectionTimeout
// 默认值（60 秒，按单次读取的空闲时间计算，不是整个请求体的总时长）。
const BodyReadIdleTimeout = 60 * time.Second

// WithBodyReadTimeout 给有请求体的请求设置读取空闲超时：客户端持续发送时不受总时长限制，停顿超过 timeout
// 时读取失败。没有请求体的请求（包括 SSE、WebSocket 握手）原样放行，不设截止时间。
//
// net/http 在处理器提前返回（没读完请求体）时，会直接关闭原始请求体并读掉剩余部分（最多 256 KiB）以复用连接，
// 这条路径不经过这里的包装。所以截止时间要落在连接上，覆盖原始关闭路径：
//   - 进入时先设一次截止时间；
//   - 每次读取前按空闲时间续期；
//   - 只有读到 EOF（请求体真实结束）才清除，服务端随后的后台读会自行清除截止时间；
//   - 处理器返回后、服务端关闭原始请求体之前，未读完的请求体再续期一次，读剩余部分时也受空闲超时约束；
//   - 包装的 Close 先续期再关闭，不在可能读取剩余部分之前清除截止时间；
//   - 读取已经失败（超时、连接错误、分块格式错误等非 EOF 错误）后不再续期：Close、处理器返回和之后的读取都沿用
//     已到的截止时间，服务端读剩余部分立即失败并关闭连接，不会再等一个空闲周期。
//
// 截止时间只约束读，不影响写响应；下一个请求开始时服务端会按 ReadHeaderTimeout、IdleTimeout 重设。
func WithBodyReadTimeout(next http.Handler, timeout time.Duration) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Body == nil || r.Body == http.NoBody {
			next.ServeHTTP(w, r)
			return
		}
		body := &idleTimeoutBody{body: r.Body, controller: http.NewResponseController(w), timeout: timeout}
		body.extend()
		r.Body = body
		next.ServeHTTP(w, r)
		if !body.finished && !body.failed {
			body.extend()
		}
	})
}

type idleTimeoutBody struct {
	body       io.ReadCloser
	controller *http.ResponseController
	timeout    time.Duration
	// finished 读到 EOF；failed 读到其它错误。两者都是终态，之后不再改截止时间。
	finished, failed bool
}

// extend 把连接的读截止时间推到 timeout 之后（连接已被接管或不支持时忽略）。
func (b *idleTimeoutBody) extend() {
	_ = b.controller.SetReadDeadline(time.Now().Add(b.timeout))
}

func (b *idleTimeoutBody) Read(p []byte) (int, error) {
	if b.finished || b.failed {
		return b.body.Read(p)
	}
	b.extend()
	n, err := b.body.Read(p)
	switch {
	case errors.Is(err, io.EOF):
		b.finished = true
		// 请求体已读完：清除截止时间，处理器执行期间服务端的后台读不受影响
		_ = b.controller.SetReadDeadline(time.Time{})
	case err != nil:
		b.failed = true
	}
	return n, err
}

// Close 提前关闭时原始请求体会读掉剩余部分，先续期让这次读取同样受空闲超时约束；读取已经失败时不续期。
func (b *idleTimeoutBody) Close() error {
	if !b.finished && !b.failed {
		b.extend()
	}
	return b.body.Close()
}
