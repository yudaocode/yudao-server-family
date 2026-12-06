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
	"yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/system/sms"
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
	envSseEnable        = "YUDAO_SSE_ENABLE"
	envSseHeartbeat     = "YUDAO_SSE_HEARTBEAT_INTERVAL"
	envSseEmitterTime   = "YUDAO_SSE_EMITTER_TIMEOUT"
	envSseRetry         = "YUDAO_SSE_RETRY_INTERVAL"
	envSseSendTimeout   = "YUDAO_SSE_SEND_TIMEOUT"
	envSseMaxFailures   = "YUDAO_SSE_MAX_SEND_FAILURES"
	envEncryptorPass    = "YUDAO_ENCRYPTOR_PASSWORD"
	envSmsCodeBegin     = "YUDAO_SMS_CODE_BEGIN"
	envSmsCodeEnd       = "YUDAO_SMS_CODE_END"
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
	// SSE yudao.sse.*，默认关闭（与 Java 一致）；时长写成 Go 的时长（如 25s、500ms）或毫秒整数。
	SSE sse.Config
	// Encryptor mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认同 Java），加密字段的 AES 密钥，
	// 只能是 16、24、32 字节。
	Encryptor *db.Encryptor
	// SmsCode yudao.sms-code.*：只有验证码范围可配置（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END，默认 100000、999999），
	// 其余取 Java 的默认值。
	SmsCode sms.CodeConfig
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
	if config.Encryptor, err = db.NewEncryptor(valueOr(envEncryptorPass, db.DefaultEncryptorPassword)); err != nil {
		return nil, fmt.Errorf("%s 不正确: %w", envEncryptorPass, err)
	}
	if config.SSE, err = loadSSEConfig(); err != nil {
		return nil, err
	}
	config.SmsCode = sms.DefaultCodeConfig()
	for _, item := range []struct {
		name  string
		value *int
	}{{envSmsCodeBegin, &config.SmsCode.BeginCode}, {envSmsCodeEnd, &config.SmsCode.EndCode}} {
		if text := os.Getenv(item.name); text != "" {
			n, err := strconv.Atoi(text)
			if err != nil || n < 0 {
				return nil, fmt.Errorf("%s 只能是非负整数", item.name)
			}
			*item.value = n
		}
	}
	if config.SmsCode.BeginCode > config.SmsCode.EndCode {
		return nil, fmt.Errorf("%s 不能大于 %s", envSmsCodeBegin, envSmsCodeEnd)
	}
	if err := config.LogLevel.UnmarshalText([]byte(strings.ToUpper(valueOr(envLogLevel, "info")))); err != nil {
		return nil, fmt.Errorf("%s 只能是 debug、info、warn 或 error", envLogLevel)
	}
	return config, nil
}

// loadSSEConfig 读取 YUDAO_SSE_*，未设置的取 SseProperties 的默认值。
func loadSSEConfig() (sse.Config, error) {
	result := sse.DefaultConfig()
	enable, err := strconv.ParseBool(valueOr(envSseEnable, "false"))
	if err != nil {
		return result, fmt.Errorf("%s 只能是 true 或 false", envSseEnable)
	}
	result.Enable = enable
	for _, item := range []struct {
		name  string
		value *time.Duration
	}{
		{envSseHeartbeat, &result.HeartbeatInterval}, {envSseEmitterTime, &result.EmitterTimeout},
		{envSseRetry, &result.RetryInterval}, {envSseSendTimeout, &result.SendTimeout},
	} {
		text := os.Getenv(item.name)
		if text == "" {
			continue
		}
		value, err := parseMillisOrDuration(text)
		if err != nil {
			return result, fmt.Errorf("%s 不是有效的时长（如 25s、500ms 或毫秒整数）", item.name)
		}
		*item.value = value
	}
	if text := os.Getenv(envSseMaxFailures); text != "" {
		n, err := strconv.Atoi(text)
		if err != nil {
			return result, fmt.Errorf("%s 只能是整数", envSseMaxFailures)
		}
		result.MaxSendFailures = n
	}
	if err := result.Validate(); err != nil {
		return result, err
	}
	return result, nil
}

// parseMillisOrDuration Spring Boot 的 Duration 绑定：纯数字按毫秒，否则按带单位的写法（这里用 Go 的时长格式）。
func parseMillisOrDuration(text string) (time.Duration, error) {
	if n, err := strconv.ParseInt(text, 10, 64); err == nil {
		return time.Duration(n) * time.Millisecond, nil
	}
	return time.ParseDuration(text)
}

func valueOr(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}
