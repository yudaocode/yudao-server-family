package sse

import (
	"crypto/rand"
	"encoding/hex"
	"errors"
	"net/http"
	"strconv"
	"sync/atomic"
	"time"
)

// connectionIDPrefix 连接编号前缀（SseConnection.CONNECTION_ID_PREFIX）。
const connectionIDPrefix = "sse:"

type sendResult int

const (
	sendSuccess sendResult = iota
	// sendSkipped 等发送锁超时，本条跳过，计入连续失败次数
	sendSkipped
	// sendFailed 连接已关闭或写出失败，连接不可再用
	sendFailed
)

var errCompleted = errors.New("SSE 连接已结束")

// Connection 一条 SSE 连接（SseConnection）。同一连接的写出由发送锁串行化，等锁超过发送超时时间即跳过。
type Connection struct {
	id          string
	tenantID    int64
	userType    int
	userID      int64
	clientID    string
	expiresTime time.Time
	// token 建连时认证用的令牌，定期复核用（家族差异，见 security.TokenCheck）；为空时不复核
	token string

	lastActive atomic.Int64 // 毫秒
	failures   atomic.Int32
	closed     atomic.Bool

	// lock 容量为 1 的发送锁（ReentrantLock#tryLock(timeout)）
	lock chan struct{}
	// completed 对应 SseEmitter#complete 之后不能再发送；只在持有发送锁时读写的 writer 才会写出
	completed    atomic.Bool
	done         chan struct{}
	writer       http.ResponseWriter
	controller   *http.ResponseController
	writeTimeout time.Duration
}

func newConnection(tenantID int64, userType int, userID int64, clientID string, expiresTime time.Time,
	writer http.ResponseWriter, writeTimeout time.Duration) *Connection {
	c := &Connection{
		id: connectionIDPrefix + randomHex(), tenantID: tenantID, userType: userType, userID: userID,
		clientID: clientID, expiresTime: expiresTime, lock: make(chan struct{}, 1), done: make(chan struct{}),
		writer: writer, controller: http.NewResponseController(writer), writeTimeout: writeTimeout,
	}
	c.lastActive.Store(time.Now().UnixMilli())
	return c
}

// ID 连接编号（sse: 加 32 位十六进制）。
func (c *Connection) ID() string { return c.id }

func (c *Connection) userKey() string { return userKey(c.tenantID, c.userType, c.userID) }

// userKey SseConnection#buildUserKey：租户:用户类型:用户编号。
func userKey(tenantID int64, userType int, userID int64) string {
	return strconv.FormatInt(tenantID, 10) + ":" + strconv.Itoa(userType) + ":" + strconv.FormatInt(userID, 10)
}

func (c *Connection) tryLock(timeout time.Duration) bool {
	select {
	case c.lock <- struct{}{}:
		return true
	default:
	}
	timer := time.NewTimer(timeout)
	defer timer.Stop()
	select {
	case c.lock <- struct{}{}:
		return true
	case <-timer.C:
		return false
	}
}

func (c *Connection) unlock() { <-c.lock }

// send SseConnection#send：已关闭返回失败；等锁超时记一次失败并跳过；写出成功时刷新活跃时间、清零失败次数。
func (c *Connection) send(frame []byte, timeout time.Duration) sendResult {
	if c.closed.Load() {
		return sendFailed
	}
	if !c.tryLock(timeout) {
		c.failures.Add(1)
		return sendSkipped
	}
	defer c.unlock()
	if c.closed.Load() {
		return sendFailed
	}
	if err := c.write(frame); err != nil {
		return sendFailed
	}
	c.lastActive.Store(time.Now().UnixMilli())
	c.failures.Store(0)
	return sendSuccess
}

// closeWithLastEvent SseConnection#closeWithLastEvent：拿到锁时先发最后一个事件（失败忽略），之后都结束响应。
func (c *Connection) closeWithLastEvent(frame []byte, timeout time.Duration) {
	locked := c.tryLock(timeout)
	if locked {
		_ = c.write(frame)
	}
	c.complete()
	if locked {
		c.unlock()
	}
}

// write 调用方持有发送锁。每次写出设置写超时（发送超时时间），写完立即刷出。
func (c *Connection) write(frame []byte) error {
	if c.completed.Load() {
		return errCompleted
	}
	_ = c.controller.SetWriteDeadline(time.Now().Add(c.writeTimeout))
	if _, err := c.writer.Write(frame); err != nil {
		return err
	}
	return c.controller.Flush()
}

// complete SseEmitter#complete：通知处理请求的 goroutine 结束响应。
func (c *Connection) complete() {
	if c.completed.CompareAndSwap(false, true) {
		close(c.done)
	}
}

// markClosed 首次标记关闭时返回 true。
func (c *Connection) markClosed() bool { return c.closed.CompareAndSwap(false, true) }

// randomHex hutool IdUtil#fastSimpleUUID：随机 UUID（版本 4）去掉连字符。
func randomHex() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return hex.EncodeToString(b[:])
}
