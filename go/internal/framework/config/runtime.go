// Package config 共享运行配置与日志初始化：数据库、Redis、监听地址、时区与日志级别，全部来自环境变量。
// 业务模块（system、infra）的配置由 internal/app 组合，本包不引用业务。
package config

import (
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// 环境变量名，与 Rust 实现一致，方便共用 E2E 入口。
const (
	envDatabaseURL     = "YUDAO_DATABASE_URL"
	envDatabaseMaxOpen = "YUDAO_DATABASE_MAX_OPEN_CONNS"
	envRedisURL        = "YUDAO_REDIS_URL"
	envServerAddr      = "YUDAO_SERVER_ADDR"
	envTimeZone        = "YUDAO_TIME_ZONE"
)

// Runtime 各模块共用的运行配置。连接串含密码，不实现 String 以免误打日志。
type Runtime struct {
	DatabaseURL string
	// DatabaseMaxOpenConns 连接池上限，默认 20。设为 1 可检查事务里是否另取了池连接（单连接时会卡住直到超时）。
	DatabaseMaxOpenConns int
	RedisURL             string
	// ServerAddr 监听地址，默认 127.0.0.1:48080；127.0.0.1:0 表示随机端口，实际地址写在「开始监听」日志里。
	ServerAddr string
	// TimeZone 服务端时区，datetime 列按它解析与写入，默认 Asia/Shanghai（与对照的 Java 服务一致）。
	TimeZone *time.Location
	// LogLevel YUDAO_LOG_LEVEL，默认 info，由 LoadLogLevel 读取。
	LogLevel slog.Level
}

// LoadRuntime 读取并校验数据库、Redis、监听地址、时区与连接池上限；日志级别由 LoadLogLevel 单独读取。
func LoadRuntime() (Runtime, error) {
	runtime := Runtime{
		DatabaseURL: os.Getenv(envDatabaseURL),
		RedisURL:    os.Getenv(envRedisURL),
		ServerAddr:  EnvOr(envServerAddr, "127.0.0.1:48080"),
	}
	if runtime.DatabaseURL == "" {
		return runtime, fmt.Errorf("缺少环境变量 %s（mysql://用户:密码@主机:端口/库名）", envDatabaseURL)
	}
	if runtime.RedisURL == "" {
		return runtime, fmt.Errorf("缺少环境变量 %s（redis://:密码@主机:端口/库号）", envRedisURL)
	}
	zone, err := time.LoadLocation(EnvOr(envTimeZone, "Asia/Shanghai"))
	if err != nil {
		return runtime, fmt.Errorf("%s 不是有效的时区: %w", envTimeZone, err)
	}
	runtime.TimeZone = zone
	maxOpen, err := strconv.Atoi(EnvOr(envDatabaseMaxOpen, strconv.Itoa(db.DefaultMaxOpenConns)))
	if err != nil || maxOpen < 1 {
		return runtime, fmt.Errorf("%s 只能是正整数", envDatabaseMaxOpen)
	}
	runtime.DatabaseMaxOpenConns = maxOpen
	return runtime, nil
}

// EnvOr 读取环境变量，未设置或为空串时取 fallback。
func EnvOr(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}

// ParseDuration Spring Boot 的 Duration 绑定：纯数字按毫秒，否则按带单位的写法（这里用 Go 的时长格式）。
func ParseDuration(text string) (time.Duration, error) {
	if n, err := strconv.ParseInt(text, 10, 64); err == nil {
		return time.Duration(n) * time.Millisecond, nil
	}
	return time.ParseDuration(text)
}
