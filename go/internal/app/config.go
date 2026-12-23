package app

import (
	"fmt"
	"net/url"
	"os"
	"strconv"
	"time"

	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/config"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/mq"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/system/sms"
)

// 环境变量名，与 Rust 实现一致，方便共用 E2E 入口；共享运行配置的变量在 framework/config。
const (
	envOpenAPIEnable    = "YUDAO_OPENAPI_ENABLE"
	envJobCluster       = "YUDAO_JOB_CLUSTER_ENABLE"
	envCaptchaEnable    = "YUDAO_CAPTCHA_ENABLE"
	envCaptchaType      = "YUDAO_CAPTCHA_TYPE"
	envCaptchaWaterMark = "YUDAO_CAPTCHA_WATER_MARK"
	envAccessLogEnable  = "YUDAO_ACCESS_LOG_ENABLE"
	envWebSocketEnable  = "YUDAO_WEBSOCKET_ENABLE"
	envSseEnable        = "YUDAO_SSE_ENABLE"
	envSseHeartbeat     = "YUDAO_SSE_HEARTBEAT_INTERVAL"
	envSseEmitterTime   = "YUDAO_SSE_EMITTER_TIMEOUT"
	envSseRetry         = "YUDAO_SSE_RETRY_INTERVAL"
	envSseSendTimeout   = "YUDAO_SSE_SEND_TIMEOUT"
	envSseMaxFailures   = "YUDAO_SSE_MAX_SEND_FAILURES"
	envEncryptorPass    = "YUDAO_ENCRYPTOR_PASSWORD"
	envSmsCodeBegin     = "YUDAO_SMS_CODE_BEGIN"
	envSmsCodeEnd       = "YUDAO_SMS_CODE_END"
	envSocialAPIBase    = "YUDAO_SOCIAL_API_BASE_OVERRIDE"
	// 推送连接的凭据复核间隔（家族差异，同 .NET、PHP）：WebSocket 与 SSE 共用，WebSocket 另认设置时优先的
	// YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL（公共 E2E 的 ws_support 读它）
	envPushRecheck    = "YUDAO_PUSH_RECHECK_INTERVAL"
	envWsCredentialCk = "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL"
)

// PushRecheckConfig 推送连接的凭据复核间隔（见 security.TokenCheck），默认都是 25 秒。
type PushRecheckConfig struct {
	WebSocket time.Duration
	SSE       time.Duration
}

// Config 进程配置，全部来自环境变量：共享运行配置（framework/config）加上 system、infra 用到的配置。
type Config struct {
	JobCluster bool
	config.Runtime
	// CaptchaEnable yudao.captcha.enable，默认 true。
	CaptchaEnable bool
	// CaptchaType aj.captcha.type，默认 blockPuzzle；一次部署只启用一种。
	CaptchaType captcha.Type
	// CaptchaWaterMark aj.captcha.water-mark，默认「芋道源码」。
	CaptchaWaterMark string
	// AccessLogEnable yudao.access-log.enable，默认 true（Java 缺省开启；固定 Java 的 local profile 设为 false）。
	// 只控制 API 访问日志，API 错误日志总是记录。
	AccessLogEnable bool
	OpenAPIEnable   bool
	// WebSocketEnable yudao.websocket.enable，默认 true。
	WebSocketEnable bool
	// SSE yudao.sse.*，默认关闭（与 Java 一致）；时长写成 Go 的时长（如 25s、500ms）或毫秒整数。
	SSE                        sse.Config
	WebSocketSender, SseSender mq.Config
	// Encryptor mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认同 Java），加密字段的 AES 密钥，
	// 只能是 16、24、32 字节。
	Encryptor *db.Encryptor
	// SmsCode yudao.sms-code.*：只有验证码范围可配置（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END，默认 100000、999999），
	// 其余取 Java 的默认值。
	SmsCode sms.CodeConfig
	// SocialAPIBaseOverride 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE，社交平台的服务端请求改发到本机地址；默认空。
	SocialAPIBaseOverride string
	// PushRecheck YUDAO_PUSH_RECHECK_INTERVAL、YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL。
	PushRecheck PushRecheckConfig
}

// LoadConfig 读取并校验环境变量。
func LoadConfig() (*Config, error) {
	runtime, err := config.LoadRuntime()
	if err != nil {
		return nil, err
	}
	cfg := &Config{Runtime: runtime, CaptchaWaterMark: config.EnvOr(envCaptchaWaterMark, "芋道源码")}
	enable, err := strconv.ParseBool(config.EnvOr(envCaptchaEnable, "true"))
	if err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envCaptchaEnable)
	}
	cfg.CaptchaEnable = enable
	accessLog, err := strconv.ParseBool(config.EnvOr(envAccessLogEnable, "true"))
	if err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envAccessLogEnable)
	}
	cfg.AccessLogEnable = accessLog
	cfg.OpenAPIEnable, err = strconv.ParseBool(config.EnvOr(envOpenAPIEnable, "false"))
	if err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envOpenAPIEnable)
	}
	if cfg.JobCluster, err = strconv.ParseBool(config.EnvOr(envJobCluster, "false")); err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envJobCluster)
	}
	kind, ok := captcha.ParseType(config.EnvOr(envCaptchaType, string(captcha.BlockPuzzle)))
	if !ok {
		return nil, fmt.Errorf("%s 只能是 blockPuzzle、clickWord 或 pictureWord", envCaptchaType)
	}
	cfg.CaptchaType = kind
	if cfg.Encryptor, err = db.NewEncryptor(config.EnvOr(envEncryptorPass, db.DefaultEncryptorPassword)); err != nil {
		return nil, fmt.Errorf("%s 不正确: %w", envEncryptorPass, err)
	}
	if cfg.WebSocketEnable, err = strconv.ParseBool(config.EnvOr(envWebSocketEnable, "true")); err != nil {
		return nil, fmt.Errorf("%s 只能是 true 或 false", envWebSocketEnable)
	}
	if cfg.SSE, err = loadSSEConfig(); err != nil {
		return nil, err
	}
	if cfg.WebSocketSender, err = mq.LoadConfig("websocket"); err != nil {
		return nil, err
	}
	if cfg.SseSender, err = mq.LoadConfig("sse"); err != nil {
		return nil, err
	}
	cfg.SmsCode = sms.DefaultCodeConfig()
	for _, item := range []struct {
		name  string
		value *int
	}{{envSmsCodeBegin, &cfg.SmsCode.BeginCode}, {envSmsCodeEnd, &cfg.SmsCode.EndCode}} {
		if text := os.Getenv(item.name); text != "" {
			n, err := strconv.Atoi(text)
			if err != nil || n < 0 {
				return nil, fmt.Errorf("%s 只能是非负整数", item.name)
			}
			*item.value = n
		}
	}
	if err := cfg.SmsCode.Validate(); err != nil {
		return nil, fmt.Errorf("%s、%s 不合法：%w", envSmsCodeBegin, envSmsCodeEnd, err)
	}
	if cfg.LogLevel, err = config.LoadLogLevel(); err != nil {
		return nil, err
	}
	if cfg.SocialAPIBaseOverride, err = loadSocialAPIBaseOverride(); err != nil {
		return nil, err
	}
	if cfg.PushRecheck, err = loadPushRecheck(); err != nil {
		return nil, err
	}
	return cfg, nil
}

// loadPushRecheck 读取复核间隔：时长写法同 SSE（25s、500ms 或毫秒整数），至少 1 毫秒。
func loadPushRecheck() (PushRecheckConfig, error) {
	result := PushRecheckConfig{WebSocket: security.DefaultRecheckInterval, SSE: security.DefaultRecheckInterval}
	for _, item := range []struct {
		name   string
		values []*time.Duration
	}{{envPushRecheck, []*time.Duration{&result.WebSocket, &result.SSE}}, {envWsCredentialCk, []*time.Duration{&result.WebSocket}}} {
		text := os.Getenv(item.name)
		if text == "" {
			continue
		}
		value, err := config.ParseDuration(text)
		if err != nil || value < time.Millisecond {
			return result, fmt.Errorf("%s 不是有效的时长（如 25s、500ms 或毫秒整数，至少 1ms）", item.name)
		}
		for _, target := range item.values {
			*target = value
		}
	}
	return result, nil
}

// loadSocialAPIBaseOverride 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE：只接受 http://127.0.0.1:端口（不带路径、查询串与账号），
// 社交平台请求里带着社交客户端的密钥与授权码，不能借此转发到其它主机。
func loadSocialAPIBaseOverride() (string, error) {
	text := os.Getenv(envSocialAPIBase)
	if text == "" {
		return "", nil
	}
	invalid := fmt.Errorf("%s 只能是 http://127.0.0.1:端口（仅供测试）", envSocialAPIBase)
	parsed, err := url.Parse(text)
	if err != nil || parsed.Scheme != "http" || parsed.Hostname() != "127.0.0.1" || parsed.User != nil ||
		(parsed.Path != "" && parsed.Path != "/") || parsed.RawQuery != "" || parsed.Fragment != "" || parsed.Opaque != "" {
		return "", invalid
	}
	port, err := strconv.Atoi(parsed.Port())
	if err != nil || port < 1 || port > 65535 {
		return "", invalid
	}
	return "http://127.0.0.1:" + strconv.Itoa(port), nil
}

// loadSSEConfig 读取 YUDAO_SSE_*，未设置的取 SseProperties 的默认值。
func loadSSEConfig() (sse.Config, error) {
	result := sse.DefaultConfig()
	enable, err := strconv.ParseBool(config.EnvOr(envSseEnable, "false"))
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
		value, err := config.ParseDuration(text)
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
