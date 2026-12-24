package app

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"time"

	"yudao-server-family/go/internal/framework/config"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
)

// newServer 组装 HTTP 服务。不设 ReadTimeout/WriteTimeout：它们按整个请求计时，会切断执行较久的处理器和后续 SSE/WebSocket。
// 请求体按单次读取的空闲时间限制，见 web.WithBodyReadTimeout；`OPTIONS *` 由 web.WithServerOptions 应答，
// Host 头的写法由 web.WithHostCheck 检查。
func newServer(router http.Handler) *http.Server {
	return &http.Server{
		Handler:                      web.WithServerOptions(web.WithHostCheck(web.WithBodyReadTimeout(router, web.BodyReadIdleTimeout))),
		DisableGeneralOptionsHandler: true,
		ReadHeaderTimeout:            10 * time.Second,
		IdleTimeout:                  web.BodyReadIdleTimeout,
	}
}

// serve 在 addr 上监听并提供 HTTP 服务，ctx 取消后依次停止定时任务的触发、排空 HTTP、关闭 WebSocket、
// 等待后台的短信与邮件发送。
func serve(ctx context.Context, addr string, router http.Handler, infraModule *infra.Module, systemModule *system.Module) error {
	listener, err := net.Listen("tcp", addr)
	if err != nil {
		return fmt.Errorf("监听 %s 失败: %w", addr, err)
	}
	server := newServer(router)
	if sseHandler := infraModule.SseHandler(); sseHandler != nil {
		// SSE 长连接是活跃请求，Shutdown 会一直等它们：开始停止时先发 close SHUTDOWN 并结束响应
		// （Java SseHeartbeatScheduler 的 SmartLifecycle 先于 Web 服务优雅停机）
		server.RegisterOnShutdown(sseHandler.Shutdown)
	}
	// 监听地址固定按 INFO 输出，不受 YUDAO_LOG_LEVEL 影响：随机端口时调用方（如 e2e/go/run.sh）靠这一行发现地址
	config.StartupLogger.Info("开始监听", "addr", listener.Addr().String())

	serveErr := make(chan error, 1)
	go func() { serveErr <- server.Serve(listener) }()
	select {
	case err := <-serveErr:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		slog.Info("收到停止信号，正在停止")
		// 先停止接受定时任务的触发，再排空 HTTP：Spring 按 SmartLifecycle 阶段从高到低停止，SchedulerFactoryBean
		// （Integer.MAX_VALUE，stop 即 Quartz standby）先于 Web 服务器优雅停机（MAX_VALUE - 1024）。排空期间到点的
		// 触发不再执行；正在执行的处理器由 Run 里延迟的 StopJobs 等待，之后才关库。
		infraModule.StandbyJobs()
		slog.Info("定时任务已停止接受触发，开始排空 HTTP 请求")
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		err := server.Shutdown(shutdownCtx)
		slog.Info("HTTP 请求已排空", "error", err)
		// 已升级的 WebSocket 连接不归 http.Server 管理：发 1001 关闭并等读循环退出
		if webSocketHandler := infraModule.WebSocketHandler(); webSocketHandler != nil {
			webSocketHandler.Shutdown()
		}
		// 后台短信、邮件发送用到数据库：关库前等它们结束，与 HTTP 停止共用 10 秒上限
		if !systemModule.WaitBackground(shutdownCtx) {
			slog.Warn("停止服务时仍有短信或邮件在后台发送，不再等待")
		}
		return err
	}
}
