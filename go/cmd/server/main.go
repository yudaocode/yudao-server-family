// Command server 芋道 System + Infra 的 Go 实现，单进程入口。配置见 go/AGENTS.md。
package main

import (
	"context"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	_ "time/tzdata" // 内嵌时区数据，最小镜像里也能解析 YUDAO_TIME_ZONE

	"yudao-server-family/go/internal/app"
)

func main() {
	config, err := app.LoadConfig()
	if err != nil {
		slog.Error("配置不正确", "error", err)
		os.Exit(2)
	}
	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: config.LogLevel})))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := app.Run(ctx, config); err != nil {
		slog.Error("服务异常退出", "error", err)
		os.Exit(1)
	}
}
