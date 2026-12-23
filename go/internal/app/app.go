// Package app 读取配置、装配依赖、合并路由并启动 HTTP 服务：app.go 装配与生命周期，router.go 合并路由，
// server.go 监听与优雅停止。
package app

import (
	"context"
	"log/slog"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/redis"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra"
	"yudao-server-family/go/internal/system"
	"yudao-server-family/go/internal/system/mail"
	"yudao-server-family/go/internal/system/sms"
)

// Run 启动服务，ctx 取消后优雅停止。
func Run(ctx context.Context, cfg *Config) error {
	slog.Info("时区", "timeZone", cfg.TimeZone.String())
	web.SetTimeZone(cfg.TimeZone)
	gdb, err := db.Open(cfg.DatabaseURL, cfg.TimeZone, cfg.DatabaseMaxOpenConns)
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
	redisClient, err := redis.Open(ctx, cfg.RedisURL)
	if err != nil {
		return err
	}
	defer func() { _ = redisClient.Close() }()

	engine, missing, err := captcha.NewEngine(cfg.CaptchaType, cfg.CaptchaWaterMark, redis.NewCaptchaStore(redisClient))
	if err != nil {
		return err
	}
	if len(missing) > 0 {
		slog.Warn("验证码水印含内置字体没有的字符，这些字符不会显示", "missing", string(missing))
	}
	slog.Info("验证码", "enable", cfg.CaptchaEnable, "type", string(cfg.CaptchaType))

	slog.Info("WebSocket", "enable", cfg.WebSocketEnable)
	slog.Info("SSE", "enable", cfg.SSE.Enable)
	infraModule := infra.New(gdb, redisClient,
		infra.Config{WebSocketEnable: cfg.WebSocketEnable, SSE: cfg.SSE, MasterDatabaseURL: cfg.DatabaseURL, Encryptor: cfg.Encryptor,
			TimeZone: cfg.TimeZone, JobCluster: cfg.JobCluster})
	closePush, err := infraModule.SubscribePush(ctx, redisClient, cfg.WebSocketSender, cfg.SseSender)
	if err != nil {
		return err
	}
	defer closePush()
	if cfg.SocialAPIBaseOverride != "" {
		slog.Warn("社交平台请求改发到本机测试地址，只用于测试", "env", envSocialAPIBase)
	}
	systemModule := system.New(gdb, redisClient, engine, system.Config{CaptchaEnable: cfg.CaptchaEnable,
		Sms: sms.Config{Location: cfg.TimeZone, Code: cfg.SmsCode}, Mail: mail.Config{Location: cfg.TimeZone},
		SocialAPIBaseOverride: cfg.SocialAPIBaseOverride},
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
	slog.Info("API 访问日志", "enable", cfg.AccessLogEnable)
	router := newRouter(systemModule, infraModule, web.APILogConfig{Dispatcher: logs, AccessLogEnable: cfg.AccessLogEnable}, cfg.OpenAPIEnable)
	// 推送连接的凭据复核（家族差异，见 security.TokenCheck）：WebSocket 在 serve 停止时、SSE 在 HTTP 停止开始时随
	// 各自的 Shutdown 停止
	check := security.BackendTokenCheck(systemModule.SecurityBackend())
	if webSocketHandler := infraModule.WebSocketHandler(); webSocketHandler != nil {
		webSocketHandler.StartRecheck(cfg.PushRecheck.WebSocket, check)
	}
	if sseHandler := infraModule.SseHandler(); sseHandler != nil {
		sseHandler.StartRecheck(cfg.PushRecheck.SSE, check)
	}
	slog.Info("推送连接的凭据复核", "webSocket", cfg.PushRecheck.WebSocket.String(), "sse", cfg.PushRecheck.SSE.String())
	// 定时任务：登记 system 的处理器后按 infra_job 开始调度；停止时先停调度、等处理器结束再关库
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

	return serve(ctx, cfg.ServerAddr, router, infraModule, systemModule)
}

func closeDB(gdb *gorm.DB) {
	if sqlDB, err := gdb.DB(); err == nil {
		_ = sqlDB.Close()
	}
}
