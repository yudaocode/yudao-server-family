package sms

import (
	"context"
	"fmt"
	"log/slog"
	"runtime/debug"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/javajson"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

// 发送状态（SmsSendStatusEnum）与接收状态（SmsReceiveStatusEnum）。
const (
	SendStatusInit    = 0
	SendStatusSuccess = 10
	SendStatusFailure = 20
	SendStatusIgnore  = 30

	ReceiveStatusInit    = 0
	ReceiveStatusSuccess = 10
	ReceiveStatusFailure = 20
)

// sendTimeout 后台发送一条短信（含渠道请求与回写日志）的上限。
const sendTimeout = 2 * time.Minute

// MaskedValue 短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）。
const MaskedValue = "******"

// codeParam 认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）。
const codeParam = "code"

// UserLookup 按编号取管理员手机号（SmsSendServiceImpl#sendSingleSmsToAdmin 用 AdminUserService#getUser）。
type UserLookup func(ctx context.Context, userID int64) (mobile *string, err error)

// SendSingleSmsToAdmin SmsSendServiceImpl#sendSingleSmsToAdmin：mobile 为空时取用户的手机号（userId 为 null 时查不到）。
func (s *Service) SendSingleSmsToAdmin(ctx context.Context, operator *int64, mobile string, userID *int64, lookup UserLookup,
	templateCode string, templateParams javajson.Value) (int64, error) {
	if mobile == "" && userID != nil && lookup != nil {
		found, err := lookup(ctx, *userID)
		if err != nil {
			return 0, err
		}
		if found != nil {
			mobile = *found
		}
	}
	userType := security.UserTypeAdmin
	return s.SendSingleSms(ctx, operator, mobile, userID, &userType, templateCode, templateParams)
}

// SendSingleSms SmsSendServiceImpl#sendSingleSms：校验模板 → 渠道 → 手机号 → 模板参数；模板与渠道都开启时写 INIT 日志
// 并在后台发送，否则写 IGNORE 日志、不发送。templateParams 为 null 而模板有参数时 Java 空指针，按系统异常。
func (s *Service) SendSingleSms(ctx context.Context, operator *int64, mobile string, userID *int64, userType *int,
	templateCode string, templateParams javajson.Value) (int64, error) {
	return s.sendSingleSms(ctx, operator, mobile, userID, userType, templateCode, templateParams, "")
}

// sendSingleSms SendSingleSms 的实现。maskKey 非空时日志的正文与参数把该参数换成 MaskedValue（认证验证码），渠道照常
// 收到原值；Java 原样记录。日志的渠道编码取实际发送的渠道（Java 取模板上冗余的渠道编码，渠道改编码后两者不同）。
func (s *Service) sendSingleSms(ctx context.Context, operator *int64, mobile string, userID *int64, userType *int,
	templateCode string, templateParams javajson.Value, maskKey string) (int64, error) {
	template, err := s.templateByCode(ctx, templateCode)
	if err != nil {
		return 0, err
	}
	if template == nil {
		return 0, exception.New(enums.SmsSendTemplateNotExists)
	}
	channel, err := s.GetSmsChannel(ctx, template.ChannelID)
	if err != nil {
		return 0, err
	}
	if channel == nil {
		return 0, exception.New(enums.SmsChannelNotExists)
	}
	if mobile == "" {
		return 0, exception.New(enums.SmsSendMobileNotExists)
	}
	params, err := buildTemplateParams(template, templateParams)
	if err != nil {
		return 0, err
	}
	isSend := template.Status == enums.StatusEnable && channel.Status == enums.StatusEnable
	logParams := templateParams
	if maskKey != "" {
		logParams = templateParams.With(maskKey, javajson.StringOf(MaskedValue))
	}
	content := notify.FormatContent(template.Content, logParams)
	logID, err := s.createSmsLog(ctx, operator, mobile, userID, userType, isSend, template, channel.Code, content, logParams)
	if err != nil {
		return 0, err
	}
	if isSend {
		s.runBackground(logID, func() {
			sendCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), sendTimeout)
			defer cancel()
			s.doSendSms(sendCtx, logID, mobile, template.ChannelID, template.APITemplateID, params)
		})
	}
	return logID, nil
}

// runBackground 在后台 goroutine 里执行 send，计入 s.sending（停止服务时等待）。后台 goroutine 不经过 HTTP 的恢复
// 中间件：panic 只记录类型与栈（不带值，可能含参数），不拖垮进程，日志停在 INIT。
func (s *Service) runBackground(logID int64, send func()) {
	s.sending.Add(1)
	s.pending.Add(1)
	go func() {
		defer s.sending.Done()
		defer s.pending.Add(-1)
		defer func() {
			if r := recover(); r != nil {
				slog.Error("[doSendSms][后台发送 panic]", "logId", logID, "panic", fmt.Sprintf("%T", r), "stack", string(debug.Stack()))
			}
		}()
		send()
	}()
}

// buildTemplateParams SmsSendServiceImpl#buildTemplateParams：按模板的参数名顺序（可重复）取值，值为 null 时报缺失。
func buildTemplateParams(template *model.SmsTemplate, templateParams javajson.Value) ([]KeyValue, error) {
	keys, err := notify.DecodeParams(template.Params)
	if err != nil {
		return nil, err
	}
	if keys == nil {
		return nil, fmt.Errorf("短信模板 %d 的 params 为 null", template.ID)
	}
	params := make([]KeyValue, 0, len(keys))
	for _, key := range keys {
		if templateParams.IsNull() {
			return nil, fmt.Errorf("短信模板 %s 有参数，templateParams 为 null", template.Code)
		}
		if key == nil {
			return nil, exception.New(enums.SmsSendMobileTemplateParamMiss, "null")
		}
		value := templateParams.Get(*key)
		if value.IsNull() {
			return nil, exception.New(enums.SmsSendMobileTemplateParamMiss, *key)
		}
		params = append(params, KeyValue{Key: *key, Value: value})
	}
	return params, nil
}

// createSmsLog SmsLogServiceImpl#createSmsLog：templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报
// template_params 没有默认值。
func (s *Service) createSmsLog(ctx context.Context, operator *int64, mobile string, userID *int64, userType *int, isSend bool,
	template *model.SmsTemplate, channelCode, content string, templateParams javajson.Value) (int64, error) {
	sendStatus := SendStatusIgnore
	if isSend {
		sendStatus = SendStatusInit
	}
	row := &model.SmsLog{
		ChannelID: template.ChannelID, ChannelCode: channelCode, TemplateID: template.ID,
		TemplateCode: template.Code, TemplateType: template.Type, TemplateContent: content,
		APITemplateID: template.APITemplateID, Mobile: mobile, UserID: userID, UserType: userType,
		SendStatus: sendStatus, ReceiveStatus: ReceiveStatusInit,
	}
	if !templateParams.IsNull() {
		stored := templateParams.JSON()
		row.TemplateParams = &stored
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableSmsLog, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// doSendSms SmsSendServiceImpl#doSendSms（SmsSendConsumer 异步执行）：建不出客户端（渠道已删除、配置不合法）时只记
// 日志，短信日志停在 INIT（同 Java，异常在 try 之外）；发送出错记 EXCEPTION 与原因。
func (s *Service) doSendSms(ctx context.Context, logID int64, mobile string, channelID int64, apiTemplateID string, params []KeyValue) {
	client, _, err := s.clientOfChannel(ctx, channelID)
	if err != nil {
		slog.Error("[doSendSms][获得短信客户端失败]", "logId", logID, "channelId", channelID, "error", err)
		return
	}
	result, err := client.SendSms(ctx, logID, mobile, apiTemplateID, params)
	if err == nil {
		err = s.updateSmsSendResult(ctx, logID, result.Success, result.APICode, result.APIMsg, result.APIRequestID, result.SerialNo)
	}
	if err != nil {
		slog.Error("[doSendSms][发送短信异常]", "logId", logID, "error", err)
		code, message := "EXCEPTION", rootCauseMessage(err)
		if err := s.updateSmsSendResult(ctx, logID, false, &code, &message, nil, nil); err != nil {
			slog.Error("[doSendSms][记录发送异常失败]", "logId", logID, "error", err)
		}
	}
}

// updateSmsSendResult SmsLogServiceImpl#updateSmsSendResult：updateById，null 字段不写。
func (s *Service) updateSmsSendResult(ctx context.Context, logID int64, success bool, apiSendCode, apiSendMsg, apiRequestID, apiSerialNo *string) error {
	status := SendStatusFailure
	if success {
		status = SendStatusSuccess
	}
	values := map[string]any{"send_status": status, "send_time": s.now()}
	db.SetIfNotNil(values, "api_send_code", apiSendCode)
	db.SetIfNotNil(values, "api_send_msg", apiSendMsg)
	db.SetIfNotNil(values, "api_request_id", apiRequestID)
	db.SetIfNotNil(values, "api_serial_no", apiSerialNo)
	_, err := db.Updates(logQuery(ctx, s.db).Where("id = ?", logID), values, nil)
	return err
}

// ReceiveSmsStatus SmsSendServiceImpl#receiveSmsStatus：按渠道编码的客户端解析回调，逐条更新接收结果，遇到错误即停止。
// 只更新该渠道发出的日志（Java 只按日志编号或流水号，一个渠道的回调可以改写其它渠道的日志）。
func (s *Service) ReceiveSmsStatus(ctx context.Context, channelCode, text string) error {
	client, err := s.clientOfCode(channelCode)
	if err != nil {
		return err
	}
	results, err := client.ParseReceiveStatus(text)
	if err != nil {
		return err
	}
	for _, result := range results {
		if err := s.updateSmsReceiveResult(ctx, channelCode, result); err != nil {
			return err
		}
	}
	return nil
}

// updateSmsReceiveResult SmsLogServiceImpl#updateSmsReceiveResult：报文没有日志编号（或为 0）时按流水号找日志
// （selectOne，找不到时跳过）；按编号更新，日志不存在时不报错。查找与更新都限定日志的渠道编码为回调的渠道。
func (s *Service) updateSmsReceiveResult(ctx context.Context, channelCode string, result ReceiveResult) error {
	status := ReceiveStatusFailure
	if result.Success != nil && *result.Success {
		status = ReceiveStatusSuccess
	}
	var id int64
	if result.LogID != nil {
		id = *result.LogID
	}
	if id == 0 {
		if result.SerialNo == nil {
			return nil // `api_serial_no = null` 匹配不到行
		}
		found, err := selectOne[model.SmsLog](logQuery(ctx, s.db).Where("api_serial_no = ? AND channel_code = ?", *result.SerialNo, channelCode),
			"短信日志流水号 "+*result.SerialNo)
		if err != nil || found == nil {
			return err
		}
		id = found.ID
	}
	values := map[string]any{"receive_status": status}
	db.SetIfNotNil(values, "receive_time", result.ReceiveTime)
	db.SetIfNotNil(values, "api_receive_code", result.ErrorCode)
	db.SetIfNotNil(values, "api_receive_msg", result.ErrorMsg)
	_, err := db.Updates(logQuery(ctx, s.db).Where("id = ? AND channel_code = ?", id, channelCode), values, nil)
	return err
}

// ========== 短信日志 ==========

// GetSmsLog SmsLogServiceImpl#getSmsLog。
func (s *Service) GetSmsLog(ctx context.Context, id int64) (*model.SmsLog, error) {
	return firstOf[model.SmsLog](logQuery(ctx, s.db).Where("id = ?", id))
}

// GetSmsLogPage SmsLogMapper#selectPage。
func (s *Service) GetSmsLogPage(ctx context.Context, req *SmsLogPageReqVO) (web.PageResult[SmsLogRespVO], error) {
	var rows []model.SmsLog
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(logQuery(ctx, s.db), "channel_id", req.ChannelID)
		q = db.EqIfPresent(q, "template_id", req.TemplateID)
		q = db.LikeIfPresent(q, "mobile", req.Mobile)
		q = db.EqIfPresent(q, "send_status", req.SendStatus)
		q = db.BetweenIfPresent(q, "send_time", req.SendTime[0], req.SendTime[1])
		q = db.EqIfPresent(q, "receive_status", req.ReceiveStatus)
		return db.BetweenIfPresent(q, "receive_time", req.ReceiveTime[0], req.ReceiveTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[SmsLogRespVO]{}, err
	}
	list := make([]SmsLogRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := LogRespOf(row)
		if err != nil {
			return web.PageResult[SmsLogRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[SmsLogRespVO]{List: list, Total: web.Long(total)}, nil
}
