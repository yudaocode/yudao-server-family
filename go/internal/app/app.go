// Package app 读取配置、装配依赖、合并路由并启动 HTTP 服务。
package app

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/redis"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system"
)

// Run 启动服务，ctx 取消后优雅停止。
func Run(ctx context.Context, config *Config) error {
	slog.Info("时区", "timeZone", config.TimeZone.String())
	gdb, err := db.OpenMySQL(config.DatabaseURL, config.TimeZone)
	if err != nil {
		return err
	}
	defer closeDB(gdb)
	if err := db.CheckColumns(ctx, gdb, system.RequiredColumns()); err != nil {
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

	systemModule := system.New(gdb, redisClient, engine, system.Config{CaptchaEnable: config.CaptchaEnable})
	router := newRouter(systemModule)

	listener, err := net.Listen("tcp", config.ServerAddr)
	if err != nil {
		return fmt.Errorf("监听 %s 失败: %w", config.ServerAddr, err)
	}
	server := &http.Server{Handler: router, ReadHeaderTimeout: 10 * time.Second}
	slog.Info("开始监听", "addr", listener.Addr().String())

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
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		return server.Shutdown(shutdownCtx)
	}
}

// newRouter 合并路由：/admin-api 下统一经过异常恢复、CORS 与认证中间件，每条路由再按访问规则守卫。
func newRouter(systemModule *system.Module) *gin.Engine {
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	router.HandleMethodNotAllowed = true
	router.RedirectTrailingSlash = false
	router.RedirectFixedPath = false
	router.Use(web.Recovery(), web.CORS(), web.Authenticate(systemModule.SecurityBackend()))
	router.NoRoute(web.NoRoute)
	router.NoMethod(web.NoMethod)
	systemModule.Register(web.NewRouteGroup(router.Group("/admin-api")))
	return router
}

func closeDB(gdb *gorm.DB) {
	if sqlDB, err := gdb.DB(); err == nil {
		_ = sqlDB.Close()
	}
}
