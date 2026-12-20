package sse

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"regexp"
	"sync"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
)

// Path 连接地址前缀（yudao.sse.path 的默认值），不在 /admin-api 下。
const Path = "/infra/sse"

// zombieHeartbeatTimes 超过这么多个心跳周期没有成功写出，按僵尸连接移除（SseHeartbeatScheduler）。
const zombieHeartbeatTimes = 3

var clientIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

// Config yudao.sse.*（SseProperties）。Path 固定为默认值，发送者只有 local。
type Config struct {
	// Enable yudao.sse.enable，默认 false：关闭时没有 /infra/sse 的路由，发送入口什么也不做。
	Enable            bool
	HeartbeatInterval time.Duration
	EmitterTimeout    time.Duration
	RetryInterval     time.Duration
	SendTimeout       time.Duration
	MaxSendFailures   int
}

// DefaultConfig SseProperties 的默认值。
func DefaultConfig() Config {
	return Config{
		HeartbeatInterval: 25 * time.Second, EmitterTimeout: 30 * time.Minute, RetryInterval: 5 * time.Second,
		SendTimeout: 3 * time.Second, MaxSendFailures: 3,
	}
}

// Validate 时长至少 1 毫秒（@DurationMin(millis = 1)），连续失败次数至少 1。
func (c Config) Validate() error {
	for _, item := range []struct {
		name  string
		value time.Duration
	}{{"心跳间隔", c.HeartbeatInterval}, {"连接超时时间", c.EmitterTimeout}, {"重连间隔", c.RetryInterval}, {"发送超时时间", c.SendTimeout}} {
		if item.value < time.Millisecond {
			return fmt.Errorf("SSE 的%s必须大于 0（至少 1ms）", item.name)
		}
	}
	if c.MaxSendFailures < 1 {
		return errors.New("SSE 的最大连续失败次数不能小于 1")
	}
	return nil
}

// Handler /infra/sse/connect、/infra/sse/close（framework.sse 的 SseController）与心跳（SseHeartbeatScheduler）。
type Handler struct {
	manager  *Manager
	config   Config
	recheck  *security.Rechecker
	stop     chan struct{}
	stopOnce sync.Once
	stopped  chan struct{}
}

// NewHandler 创建处理器并启动心跳。
func NewHandler(manager *Manager, config Config) *Handler {
	h := &Handler{manager: manager, config: config, stop: make(chan struct{}), stopped: make(chan struct{})}
	go h.heartbeatLoop()
	return h
}

// Register 登记在根路由上。两条路由都要求登录（Spring Security 默认规则），不经过 TenantSecurityWebFilter
// （ApiRequestFilter 只处理 API 前缀）。
func (h *Handler) Register(router gin.IRoutes) {
	router.GET(Path+"/connect", web.NonAPIGuard(), h.connect)
	router.POST(Path+"/close", web.NonAPIGuard(), h.close)
}

// Shutdown 停止心跳，拒绝新连接，向全部连接发 close SHUTDOWN 并结束响应（SseHeartbeatScheduler#stop）。
// Java 的 SmartLifecycle 在 Web 服务优雅停机之前执行；这里由 http.Server#RegisterOnShutdown 调用，
// 否则 Shutdown 会一直等这些长连接。
func (h *Handler) Shutdown() {
	h.recheck.Stop()
	h.stopOnce.Do(func() { close(h.stop) })
	<-h.stopped
	h.manager.Shutdown()
}

// StartRecheck 每隔 interval 用建连令牌复核全部连接，令牌失效的发 close TOKEN_INVALID 后结束（家族差异，见
// security.TokenCheck；与心跳是两个定时器，心跳仍按建连令牌的过期时间关闭）；复核出错的保留。只在开始对外服务前
// 调用一次，Shutdown 时停止。
func (h *Handler) StartRecheck(interval time.Duration, check security.TokenCheck) {
	h.recheck = security.StartRechecker(interval, func(ctx context.Context) { h.Recheck(ctx, check) })
}

// Recheck 复核一轮：已关闭与没有令牌的连接跳过。
func (h *Handler) Recheck(ctx context.Context, check security.TokenCheck) {
	for _, connection := range h.manager.all() {
		if ctx.Err() != nil {
			return
		}
		if connection.closed.Load() || connection.token == "" ||
			security.TokenStillValid(ctx, check, connection.token, "SSE", connection.id) {
			continue
		}
		slog.Info("推送连接的令牌已失效，关闭连接", "kind", "SSE", "connection", connection.id, "user", connection.userKey())
		h.manager.close(connection, ReasonTokenInvalid)
	}
}

// connect SseController#connect：clientId 不合法 400；停机中 503；否则先写 connected 事件，再保持连接直到被关闭、
// 客户端断开或连接超时。
func (h *Handler) connect(c *gin.Context) {
	user := web.LoginUser(c)
	clientID, _ := web.ParamsOf(c).String("clientId")
	if clientID != "" && !clientIDPattern.MatchString(clientID) {
		writeStatus(c.Writer, http.StatusBadRequest)
		return
	}
	connection := newConnection(user.TenantID, user.UserType, user.ID, clientID, user.ExpiresTime, c.Writer, h.config.SendTimeout)
	connection.token = web.ObtainAuthorization(c)
	// 建立期间持有发送锁：注册之后投递的业务事件排在 connected 之后（Java 在响应返回前缓存早发的事件）
	connection.lock <- struct{}{}
	if !h.manager.register(connection) {
		connection.markClosed()
		connection.complete()
		connection.unlock()
		slog.Warn("SSE 连接被拒绝，服务停机中", "user", connection.userKey(), "path", c.Request.URL.Path)
		writeStatus(c.Writer, http.StatusServiceUnavailable)
		return
	}
	header := c.Writer.Header()
	header.Set("Content-Type", "text/event-stream;charset=UTF-8")
	header.Set("Cache-Control", "no-cache, no-transform")
	header.Set("X-Accel-Buffering", "no")
	if c.Request.ProtoMajor == 1 {
		header.Set("Connection", "keep-alive")
	}
	c.Writer.WriteHeader(http.StatusOK)
	err := connection.write(encodeConnected(connection.id, h.config.HeartbeatInterval.Milliseconds(),
		h.config.RetryInterval.Milliseconds(), time.Now().UnixMilli()))
	connection.unlock()
	if err != nil {
		h.manager.abort(connection)
	} else {
		slog.Info("SSE 连接已建立", "connection", connection.id, "user", connection.userKey(), "clientId", clientID,
			"lastEventId", c.GetHeader("Last-Event-ID"))
	}
	h.hold(c, connection)
}

// hold 等到连接结束。客户端断开时 Go 由请求上下文立即得知（Java 要等下一次写出失败）。
func (h *Handler) hold(c *gin.Context, connection *Connection) {
	timer := time.NewTimer(h.config.EmitterTimeout)
	defer timer.Stop()
	select {
	case <-connection.done:
	case <-c.Request.Context().Done():
		connection.markClosed()
		h.manager.remove(connection)
	case <-timer.C:
		// SseEmitter 超时：onTimeout 里 abort，不发 close 事件
		slog.Debug("SSE 连接超时，等待客户端重连", "connection", connection.id)
		h.manager.abort(connection)
	}
	// 处理器返回后不能再写响应：等正在写出的发送结束，之后的发送都按已结束失败
	connection.lock <- struct{}{}
	connection.complete()
	_ = connection.controller.SetWriteDeadline(time.Time{})
	connection.unlock()
}

// close SseController#close：连接不在本节点返回 false；不是自己的连接（租户、用户类型、用户编号任一不同）返回 403；
// 否则发 close CLIENT_CLOSE 后返回 true。
func (h *Handler) close(c *gin.Context) {
	id, err := web.ParamsOf(c).RequiredString("connectionId")
	if err != nil {
		web.Fail(c, err)
		return
	}
	connection := h.manager.get(id)
	if connection == nil {
		web.Success(c, false)
		return
	}
	user := web.LoginUser(c)
	if connection.tenantID != user.TenantID || connection.userType != user.UserType || connection.userID != user.ID {
		slog.Warn("尝试关闭他人的 SSE 连接", "tenantId", user.TenantID, "userType", user.UserType, "userId", user.ID, "connection", id)
		web.Fail(c, exception.New(exception.Forbidden))
		return
	}
	h.manager.close(connection, ReasonClientClose)
	web.Success(c, true)
}

// heartbeatLoop 按固定间隔（上一轮结束后再计时，scheduleWithFixedDelay）检查全部连接。
func (h *Handler) heartbeatLoop() {
	defer close(h.stopped)
	timer := time.NewTimer(h.config.HeartbeatInterval)
	defer timer.Stop()
	for {
		select {
		case <-h.stop:
			return
		case <-timer.C:
			h.heartbeat()
			timer.Reset(h.config.HeartbeatInterval)
		}
	}
}

// heartbeat SseHeartbeatScheduler#heartbeat：令牌已过期发 close TOKEN_INVALID；超过 3 个周期没有成功写出按僵尸连接
// 移除；否则发心跳注释，写出失败移除。
func (h *Handler) heartbeat() {
	now := time.Now()
	for _, connection := range h.manager.all() {
		h.heartbeatOne(connection, now)
	}
}

func (h *Handler) heartbeatOne(connection *Connection, now time.Time) {
	defer func() {
		if recovered := recover(); recovered != nil {
			slog.Error("SSE 心跳异常", "connection", connection.id, "panic", recovered)
		}
	}()
	if !connection.expiresTime.IsZero() && now.After(connection.expiresTime) {
		h.manager.close(connection, ReasonTokenInvalid)
		return
	}
	if now.UnixMilli()-connection.lastActive.Load() > h.config.HeartbeatInterval.Milliseconds()*zombieHeartbeatTimes {
		slog.Warn("SSE 连接超过 3 个心跳周期未活跃，清理连接", "connection", connection.id)
		h.manager.abort(connection)
		return
	}
	if connection.send(encodeHeartbeat(now.UnixMilli()), h.config.SendTimeout) == sendFailed {
		slog.Info("SSE 心跳发送失败，移除连接", "connection", connection.id)
		h.manager.abort(connection)
	}
}

// writeStatus ResponseEntity.status(...).build()：只有状态码，没有响应体与 Content-Type。
func writeStatus(w http.ResponseWriter, status int) {
	w.Header()["Content-Type"] = nil
	w.WriteHeader(status)
}
