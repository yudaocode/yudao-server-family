package config

import (
	"fmt"
	"log/slog"
	"os"
	"strings"
)

const envLogLevel = "YUDAO_LOG_LEVEL"

// LoadLogLevel 读取 YUDAO_LOG_LEVEL：debug、info、warn、error，不区分大小写，默认 info。
func LoadLogLevel() (slog.Level, error) {
	var level slog.Level
	if err := level.UnmarshalText([]byte(strings.ToUpper(EnvOr(envLogLevel, "info")))); err != nil {
		return level, fmt.Errorf("%s 只能是 debug、info、warn 或 error", envLogLevel)
	}
	return level, nil
}

// InitLogger 设置默认日志：文本格式写到标准错误，低于 LogLevel 的记录不输出。
func (r Runtime) InitLogger() {
	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: r.LogLevel})))
}

// StartupLogger 输出启动关键信息，固定 INFO 级别、与默认日志同一格式，不受 YUDAO_LOG_LEVEL 影响：
// 随机端口时调用方（如 e2e/go/run.sh）靠「开始监听」这一行发现地址。
var StartupLogger = slog.New(slog.NewTextHandler(os.Stderr, nil))
