package app

import (
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"strings"
	"time"

	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/db"
)

// 环境变量名，与 Rust 实现一致，方便共用 E2E 入口。
const (
	envDatabaseURL      = "YUDAO_DATABASE_URL"
	envDatabaseMaxOpen  = "YUDAO_DATABASE_MAX_OPEN_CONNS"
	envRedisURL         = "YUDAO_REDIS_URL"
	envServerAddr       = "YUDAO_SERVER_ADDR"
	envTimeZone         = "YUDAO_TIME_ZONE"
	envCaptchaEnable    = "YUDAO_CAPTCHA_ENABLE"
	envCaptchaType      = "YUDAO_CAPTCHA_TYPE"
	envCaptchaWaterMark = "YUDAO_CAPTCHA_WATER_MARK"
	envLogLevel         = "YUDAO_LOG_LEVEL"
	envAccessLogEnable  = "YUDAO_ACCESS_LOG_ENABLE"
)

// Config 进程配置，全部来自环境变量。连接串含密码，不实现 String 以免误打日志。
type Config struct {
	DatabaseURL string
	// DatabaseMaxOpenConns 连接池上限，默认 20。设为 1 可检查事务里是否另取了池连接（单连接时会卡住直到超时）。
	DatabaseMaxOpenConns int
	RedisURL             string
	// ServerAddr 监听地址，默认 127.0.0.1:48080；127.0.0.1:0 表示随机端口，实际地址写在「开始监听」日志里。
	ServerAddr string
	// TimeZone 服务端时区，datetime 列按它解析与写入，默认 Asia/Shanghai（与对照的 Java 服务一致）。
	TimeZone *time.Location
	// CaptchaEnable yudao.captcha.enable，默认 true。
	CaptchaEnable bool
	// CaptchaType aj.captcha.type，默认 blockPuzzle；一次部署只启用一种。
	CaptchaType captcha.Type
	// CaptchaWaterMark aj.captcha.water-mark，默认「芋道源码」。
	CaptchaWaterMark string
	LogLevel         slog.Level
	// AccessLogEnable yudao.access-log.enable，默认 true（Java 缺省开启；固定 Java 的 local profile 设为 false）。
	// 只控制 API 访问日志，API 错误日志总是记录。
	AccessLogEnable bool
}

// LoadConfig 读取并校验环境变量。
func LoadConfig() (*Config, error) {
	config := &Config{
		DatabaseURL:      os.Getenv(envDatabaseURL),
		RedisURL:         os.Getenv(envRedisURL),
		ServerAddr:       valueOr(envServerAddr, "127.0.0.1:48080"),
		CaptchaWaterMark: valueOr(envCaptchaWaterMark, "芋道源码"),
	}
	if config.DatabaseURL == "" {
		return nil, fmt.Errorf("缺少环境变量 %s（mysql://用户:密码@主机:端口/库名）", envDatabaseURL)
	}
	if config.RedisURL == "" {
		return nil, fmt.Errorf("缺少环境变量 %s（redis://:密码@主机:端口/库号）", envRedisURL)
	}
	zone, err := time.LoadLocation(valueOr(envTimeZone, "Asia/Shanghai"))
	if err != nil {
		return nil, fmt.Errorf("%s 不是有效的时区: %w", envTimeZone, err)
	}
	config.TimeZone = zone
	maxOpen, err := strconv.Atoi(valueOr(envDatabaseMaxOpen, strconv.Itoa(db.DefaultMaxOpenConns)))
	if err != nil || maxOpen < 1 {
		return nil, fmt.Errorf("%s 只能是正整数", envDatabaseMaxOpen)
	}
	config.DatabaseMaxOpenConns = maxOpen
	enable, err := strconv.ParseBool(valueOr(envCaptchaEnable, "true"))
	if err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envCaptchaEnable)
	}
	config.CaptchaEnable = enable
	accessLog, err := strconv.ParseBool(valueOr(envAccessLogEnable, "true"))
	if err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envAccessLogEnable)
	}
	config.AccessLogEnable = accessLog
	kind, ok := captcha.ParseType(valueOr(envCaptchaType, string(captcha.BlockPuzzle)))
	if !ok {
		return nil, fmt.Errorf("%s 只能是 blockPuzzle、clickWord 或 pictureWord", envCaptchaType)
	}
	config.CaptchaType = kind
	if err := config.LogLevel.UnmarshalText([]byte(strings.ToUpper(valueOr(envLogLevel, "info")))); err != nil {
		return nil, fmt.Errorf("%s 只能是 debug、info、warn 或 error", envLogLevel)
	}
	return config, nil
}

func valueOr(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}
