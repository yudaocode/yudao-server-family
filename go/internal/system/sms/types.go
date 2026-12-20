// Package sms 短信渠道、模板、日志、发送、回调与验证码，对应 Java SmsChannelController、SmsTemplateController、
// SmsLogController、SmsCallbackController 与 SmsChannelServiceImpl、SmsTemplateServiceImpl、SmsLogServiceImpl、
// SmsSendServiceImpl、SmsCodeServiceImpl，渠道客户端对应 framework/sms/core/client/impl。
//
// 四张表（system_sms_channel、system_sms_template、system_sms_log、system_sms_code）都标注 @TenantIgnore。
package sms

import (
	"context"
	"time"

	"yudao-server-family/go/internal/framework/common/util/json"
)

// 渠道编码，对应 Java SmsChannelEnum。
const (
	ChannelDebugDingTalk = "DEBUG_DING_TALK"
	ChannelAliyun        = "ALIYUN"
	ChannelTencent       = "TENCENT"
	ChannelHuawei        = "HUAWEI"
	ChannelQiniu         = "QINIU"
)

// 短信模板的审核状态，对应 Java SmsTemplateAuditStatusEnum。
const (
	AuditChecking = 1
	AuditSuccess  = 2
	AuditFail     = 3
)

// KeyValue 有序的模板参数（Java KeyValue<String, Object>），值是 Jackson 读到的 Map 成员。
type KeyValue struct {
	Key   string
	Value json.Value
}

// ChannelProperties 渠道配置，对应 Java SmsChannelProperties（由 SmsChannelDO 复制）。
type ChannelProperties struct {
	ID          int64
	Signature   *string
	Code        string
	APIKey      *string
	APISecret   *string
	CallbackURL *string
}

// SendResult 发送结果，对应 Java SmsSendRespDTO（字段为 null 时为 nil）。
type SendResult struct {
	Success      bool
	APICode      *string
	APIMsg       *string
	APIRequestID *string
	SerialNo     *string
}

// ReceiveResult 接收结果，对应 Java SmsReceiveRespDTO。ReceiveTime 是 Java LocalDateTime 的墙上时间，放在服务配置的
// 时区里（同数据库读写用的时区）。
type ReceiveResult struct {
	Success     *bool
	ErrorCode   *string
	ErrorMsg    *string
	Mobile      *string
	ReceiveTime *time.Time
	SerialNo    *string
	LogID       *int64
}

// TemplateResult 渠道侧的短信模板，对应 Java SmsTemplateRespDTO。
type TemplateResult struct {
	ID          *string
	Content     *string
	AuditStatus *int
	AuditReason *string
}

// Client 渠道客户端，对应 Java SmsClient。
type Client interface {
	// SendSms 发送短信。返回 error 对应 Java sendSms 抛出的异常（调用方记 EXCEPTION）。
	SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error)
	// ParseReceiveStatus 解析回调报文。返回 error 对应 Java 解析时抛出的异常（回调按系统异常）。
	ParseReceiveStatus(text string) ([]ReceiveResult, error)
	// GetSmsTemplate 查询渠道侧模板，nil 表示不存在。返回 error 对应 Java 抛出的异常，调用方把 RootCauseMessage
	// （见 JavaError）拼进 1_002_012_002。
	GetSmsTemplate(ctx context.Context, apiTemplateID string) (*TemplateResult, error)
}

// JavaError 带 Java 异常类名的错误，Error() 为 ExceptionUtil.getRootCauseMessage 的「类名: 消息」。
// 用于 Java 里由 Assert、switch default 等抛出、文案确定的异常。
type JavaError struct {
	Class   string
	Message string
}

func (e *JavaError) Error() string {
	return e.Class + ": " + e.Message
}

// illegalArgument hutool Assert 与 IllegalArgumentException 的错误。
func illegalArgument(message string) error {
	return &JavaError{Class: "IllegalArgumentException", Message: message}
}
