// Package app 读取配置、装配依赖、合并路由并启动 HTTP 服务。
package app

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"time"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/redis"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
	"yudao-server-family/go/internal/system/mail"
	"yudao-server-family/go/internal/system/sms"
)

// Run 启动服务，ctx 取消后优雅停止。
func Run(ctx context.Context, config *Config) error {
	slog.Info("时区", "timeZone", config.TimeZone.String())
	web.SetTimeZone(config.TimeZone)
	gdb, err := db.OpenMySQL(config.DatabaseURL, config.TimeZone, config.DatabaseMaxOpenConns)
	if err != nil {
		return err
	}
	defer closeDB(gdb)
	if err := db.CheckColumns(ctx, gdb, system.RequiredColumns()); err != nil {
		return err
	}
	if err := db.CheckColumns(ctx, gdb, infra.RequiredColumns()); err != nil {
		return err
	}
	redisClient, err := redis.Open(ctx, config.RedisURL)
	if err != nil {
		return err
	}
	defer func() { _ = redisClient.Close() }()

	engine, missing, err := captcha.NewEngine(config.CaptchaType, config.CaptchaWaterMark, redis.NewCaptchaStore(redisClient))
	if err != nil {
		return err
	}
	if len(missing) > 0 {
		slog.Warn("验证码水印含内置字体没有的字符，这些字符不会显示", "missing", string(missing))
	}
	slog.Info("验证码", "enable", config.CaptchaEnable, "type", string(config.CaptchaType))

	slog.Info("SSE", "enable", config.SSE.Enable)
	infraModule := infra.New(gdb, redisClient,
		infra.Config{SSE: config.SSE, MasterDatabaseURL: config.DatabaseURL, Encryptor: config.Encryptor,
			TimeZone: config.TimeZone})
	if config.SocialAPIBaseOverride != "" {
		slog.Warn("社交平台请求改发到本机测试地址，只用于测试", "env", envSocialAPIBase)
	}
	systemModule := system.New(gdb, redisClient, engine, system.Config{CaptchaEnable: config.CaptchaEnable,
		Sms: sms.Config{Location: config.TimeZone, Code: config.SmsCode}, Mail: mail.Config{Location: config.TimeZone},
		SocialAPIBaseOverride: config.SocialAPIBaseOverride},
		system.InfraAPI{WebSocketSender: infraModule.WebSocketSenderAPI(), SseSender: infraModule.SseSenderAPI(),
			Config: infraModule.ConfigAPI()})
	infraModule.SetDictAPI(systemModule.DictAPI())
	// API 访问日志与错误日志在请求之外异步写入，停止服务时等队列写完再关库
	logs := apilog.NewDispatcher(infraModule.APILogWriter())
	defer func() {
		closeCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		logs.Close(closeCtx)
	}()
	slog.Info("API 访问日志", "enable", config.AccessLogEnable)
	router := newRouter(systemModule, infraModule, web.APILogConfig{Dispatcher: logs, AccessLogEnable: config.AccessLogEnable})
	// 定时任务（本地模式）：登记 system 的处理器后按 infra_job 开始调度；停止时先停调度、等处理器结束再关库
	infraModule.RegisterJobHandlers(systemModule.JobHandlers()...)
	if err := infraModule.StartJobs(ctx); err != nil {
		return err
	}
	defer func() {
		stopCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if !infraModule.StopJobs(stopCtx) {
			slog.Warn("停止服务时仍有定时任务在执行，已取消，不再等待")
			return
		}
		slog.Info("定时任务的处理器已全部结束")
	}()

	listener, err := net.Listen("tcp", config.ServerAddr)
	if err != nil {
		return fmt.Errorf("监听 %s 失败: %w", config.ServerAddr, err)
	}
	// 不设 ReadTimeout/WriteTimeout：它们按整个请求计时，会切断执行较久的处理器和后续 SSE/WebSocket。
	// 请求体按单次读取的空闲时间限制，见 web.WithBodyReadTimeout。
	server := &http.Server{
		Handler:           web.WithBodyReadTimeout(router, web.BodyReadIdleTimeout),
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       web.BodyReadIdleTimeout,
	}
	if sseHandler := infraModule.SseHandler(); sseHandler != nil {
		// SSE 长连接是活跃请求，Shutdown 会一直等它们：开始停止时先发 close SHUTDOWN 并结束响应
		// （Java SseHeartbeatScheduler 的 SmartLifecycle 先于 Web 服务优雅停机）
		server.RegisterOnShutdown(sseHandler.Shutdown)
	}
	// 监听地址固定按 INFO 输出，不受 YUDAO_LOG_LEVEL 影响：随机端口时调用方（如 e2e/go/run.sh）靠这一行发现地址
	startupLogger.Info("开始监听", "addr", listener.Addr().String())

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
		// 触发不再执行；正在执行的处理器由上面延迟的 StopJobs 等待，之后才关库。
		infraModule.StandbyJobs()
		slog.Info("定时任务已停止接受触发，开始排空 HTTP 请求")
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		err := server.Shutdown(shutdownCtx)
		slog.Info("HTTP 请求已排空", "error", err)
		// 已升级的 WebSocket 连接不归 http.Server 管理：发 1001 关闭并等读循环退出
		infraModule.WebSocketHandler().Shutdown()
		// 后台短信、邮件发送用到数据库：关库前等它们结束，与 HTTP 停止共用 10 秒上限
		if !systemModule.WaitBackground(shutdownCtx) {
			slog.Warn("停止服务时仍有短信或邮件在后台发送，不再等待")
		}
		return err
	}
}

// newRouter 合并路由：统一经过异常恢复、CORS、API 日志与认证中间件，/admin-api 下每条路由再按访问规则守卫。
// API 日志之内再放一层异常恢复：处理器 panic 时先按系统异常响应（写错误日志、记下结果码），访问日志再记录。
func newRouter(systemModule *system.Module, infraModule *infra.Module, apiLog web.APILogConfig) *gin.Engine {
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	router.HandleMethodNotAllowed = true
	router.RedirectTrailingSlash = false
	router.RedirectFixedPath = false
	router.Use(web.Recovery(), web.CORS(), web.APILog(apiLog), web.Recovery(), web.Authenticate(systemModule.SecurityBackend()))
	routes := web.NewRouteGroup(router.Group("/admin-api"))
	router.NoRoute(routes.NoRoute)
	router.NoMethod(routes.NoMethod)
	systemModule.Register(routes)
	infraModule.Register(routes)
	infraModule.WebSocketHandler().Register(router)
	if sseHandler := infraModule.SseHandler(); sseHandler != nil {
		sseHandler.Register(router)
	}
	return router
}

// startupLogger 输出启动关键信息，固定 INFO 级别、与默认日志同一格式。
var startupLogger = slog.New(slog.NewTextHandler(os.Stderr, nil))

func closeDB(gdb *gorm.DB) {
	if sqlDB, err := gdb.DB(); err == nil {
		_ = sqlDB.Close()
	}
}
