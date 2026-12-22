package sms

import (
	"errors"
	"io"
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

// SmsChannelSaveReqVO 管理后台 - 短信渠道创建/修改 Request VO。
type SmsChannelSaveReqVO struct {
	ID          *int64  `json:"id"`
	Signature   *string `json:"signature" validate:"required" msg:"required=短信签名不能为空"`
	Code        *string `json:"code" validate:"required" msg:"required=渠道编码不能为空"`
	Status      *int32  `json:"status" validate:"required" msg:"required=启用状态不能为空"`
	Remark      *string `json:"remark"`
	APIKey      *string `json:"apiKey" validate:"required" msg:"required=短信 API 的账号不能为空"`
	APISecret   *string `json:"apiSecret"`
	CallbackURL *string `json:"callbackUrl" validate:"omitnil,url" msg:"url=回调 URL 格式不正确"`
}

// SmsChannelPageReqVO 管理后台 - 短信渠道分页 Request VO（@Valid）。
type SmsChannelPageReqVO struct {
	Page       web.PageParam
	Status     *int32
	Signature  *string
	CreateTime web.TimeRange
}

// SmsChannelRespVO 管理后台 - 短信渠道 Response VO。
type SmsChannelRespVO struct {
	ID          web.Long `json:"id"`
	Signature   string   `json:"signature"`
	Code        string   `json:"code"`
	Status      int      `json:"status"`
	Remark      *string  `json:"remark"`
	APIKey      string   `json:"apiKey"`
	APISecret   *string  `json:"apiSecret"`
	CallbackURL *string  `json:"callbackUrl"`
	CreateTime  web.Time `json:"createTime"`
}

// ChannelRespOf SmsChannelDO 转 SmsChannelRespVO。
func ChannelRespOf(row model.SmsChannel) SmsChannelRespVO {
	return SmsChannelRespVO{
		ID: web.Long(row.ID), Signature: row.Signature, Code: row.Code, Status: row.Status, Remark: row.Remark,
		APIKey: row.APIKey, APISecret: row.APISecret, CallbackURL: row.CallbackURL, CreateTime: web.Time(row.CreateTime),
	}
}

// SmsChannelSimpleRespVO 管理后台 - 短信渠道精简 Response VO。
type SmsChannelSimpleRespVO struct {
	ID        web.Long `json:"id"`
	Signature string   `json:"signature"`
	Code      string   `json:"code"`
}

// SmsTemplateSaveReqVO 管理后台 - 短信模板创建/修改 Request VO。
type SmsTemplateSaveReqVO struct {
	ID            *int64  `json:"id"`
	Type          *int32  `json:"type" validate:"required" msg:"required=短信类型不能为空"`
	Status        *int32  `json:"status" validate:"required" msg:"required=开启状态不能为空"`
	Code          *string `json:"code" validate:"required" msg:"required=模板编码不能为空"`
	Name          *string `json:"name" validate:"required" msg:"required=模板名称不能为空"`
	Content       *string `json:"content" validate:"required" msg:"required=模板内容不能为空"`
	Remark        *string `json:"remark"`
	APITemplateID *string `json:"apiTemplateId" validate:"required" msg:"required=短信 API 的模板编号不能为空"`
	ChannelID     *int64  `json:"channelId" validate:"required" msg:"required=短信渠道编号不能为空"`
}

// SmsTemplatePageReqVO 管理后台 - 短信模板分页 Request VO（@Valid）。
type SmsTemplatePageReqVO struct {
	Page          web.PageParam
	Type          *int32
	Status        *int32
	Code          *string
	Content       *string
	APITemplateID *string
	ChannelID     *int64
	CreateTime    web.TimeRange
}

// SmsTemplateRespVO 管理后台 - 短信模板 Response VO。
type SmsTemplateRespVO struct {
	ID            web.Long         `json:"id"`
	Type          int              `json:"type"`
	Status        int              `json:"status"`
	Code          string           `json:"code"`
	Name          string           `json:"name"`
	Content       string           `json:"content"`
	Params        notify.ParamList `json:"params"`
	Remark        *string          `json:"remark"`
	APITemplateID string           `json:"apiTemplateId"`
	ChannelID     web.Long         `json:"channelId"`
	ChannelCode   string           `json:"channelCode"`
	CreateTime    web.Time         `json:"createTime"`
}

// TemplateRespOf SmsTemplateDO 转 SmsTemplateRespVO：params 列不是字符串数组时报错（JacksonTypeHandler 解析失败）。
func TemplateRespOf(row model.SmsTemplate) (SmsTemplateRespVO, error) {
	params, err := notify.DecodeParams(row.Params)
	if err != nil {
		return SmsTemplateRespVO{}, err
	}
	return SmsTemplateRespVO{
		ID: web.Long(row.ID), Type: row.Type, Status: row.Status, Code: row.Code, Name: row.Name, Content: row.Content,
		Params: params, Remark: row.Remark, APITemplateID: row.APITemplateID, ChannelID: web.Long(row.ChannelID),
		ChannelCode: row.ChannelCode, CreateTime: web.Time(row.CreateTime),
	}, nil
}

// SmsTemplateSimpleRespVO 管理后台 - 短信模板的精简 Response VO。
type SmsTemplateSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
	Code string   `json:"code"`
}

// SmsTemplateSendReqVO 管理后台 - 短信模板的发送 Request VO。
type SmsTemplateSendReqVO struct {
	Mobile         *string    `json:"mobile" validate:"required" msg:"required=手机号不能为空"`
	TemplateCode   *string    `json:"templateCode" validate:"required" msg:"required=模板编码不能为空"`
	TemplateParams json.Value `json:"templateParams"`
}

// SmsLogPageReqVO 管理后台 - 短信日志分页 Request VO（@Valid）。
type SmsLogPageReqVO struct {
	Page          web.PageParam
	ChannelID     *int64
	TemplateID    *int64
	Mobile        *string
	SendStatus    *int32
	SendTime      web.TimeRange
	ReceiveStatus *int32
	ReceiveTime   web.TimeRange
}

// SmsLogRespVO 管理后台 - 短信日志 Response VO。templateParams 按库里的 JSON 读回后再写出。
type SmsLogRespVO struct {
	ID              web.Long   `json:"id"`
	ChannelID       web.Long   `json:"channelId"`
	ChannelCode     string     `json:"channelCode"`
	TemplateID      web.Long   `json:"templateId"`
	TemplateCode    string     `json:"templateCode"`
	TemplateType    int        `json:"templateType"`
	TemplateContent string     `json:"templateContent"`
	TemplateParams  json.Value `json:"templateParams"`
	APITemplateID   string     `json:"apiTemplateId"`
	Mobile          string     `json:"mobile"`
	UserID          *web.Long  `json:"userId"`
	UserType        *int       `json:"userType"`
	SendStatus      int        `json:"sendStatus"`
	SendTime        *web.Time  `json:"sendTime"`
	APISendCode     *string    `json:"apiSendCode"`
	APISendMsg      *string    `json:"apiSendMsg"`
	APIRequestID    *string    `json:"apiRequestId"`
	APISerialNo     *string    `json:"apiSerialNo"`
	ReceiveStatus   int        `json:"receiveStatus"`
	ReceiveTime     *web.Time  `json:"receiveTime"`
	APIReceiveCode  *string    `json:"apiReceiveCode"`
	APIReceiveMsg   *string    `json:"apiReceiveMsg"`
	CreateTime      web.Time   `json:"createTime"`
}

// LogRespOf SmsLogDO 转 SmsLogRespVO：template_params 不是 JSON 对象时报错（JacksonTypeHandler 解析失败）。
// 认证验证码模板的日志读出时遮蔽验证码（maskStoredCode），库里 Java 或旧版写入的明文不返回。
func LogRespOf(row model.SmsLog) (SmsLogRespVO, error) {
	params, err := decodeTemplateParams(row.TemplateParams)
	if err != nil {
		return SmsLogRespVO{}, err
	}
	params, row.TemplateContent = maskStoredCode(row.TemplateCode, params, row.TemplateContent)
	return SmsLogRespVO{
		ID: web.Long(row.ID), ChannelID: web.Long(row.ChannelID), ChannelCode: row.ChannelCode,
		TemplateID: web.Long(row.TemplateID), TemplateCode: row.TemplateCode, TemplateType: row.TemplateType,
		TemplateContent: row.TemplateContent, TemplateParams: params, APITemplateID: row.APITemplateID,
		Mobile: row.Mobile, UserID: web.LongPtr(row.UserID), UserType: row.UserType, SendStatus: row.SendStatus,
		SendTime: web.TimePtr(row.SendTime), APISendCode: row.APISendCode, APISendMsg: row.APISendMsg,
		APIRequestID: row.APIRequestID, APISerialNo: row.APISerialNo, ReceiveStatus: row.ReceiveStatus,
		ReceiveTime: web.TimePtr(row.ReceiveTime), APIReceiveCode: row.APIReceiveCode, APIReceiveMsg: row.APIReceiveMsg,
		CreateTime: web.Time(row.CreateTime),
	}, nil
}

// isCodeTemplate 是否为认证验证码场景的模板编码（SmsSceneEnum）。
func isCodeTemplate(templateCode string) bool {
	for _, code := range enums.SmsSceneTemplateCodes {
		if code == templateCode {
			return true
		}
	}
	return false
}

// maskStoredCode 认证验证码模板的日志：参数里的 code 换成 MaskedValue，正文里出现的该值同样替换（宁可多遮）。其它模板
// 原样返回。
func maskStoredCode(templateCode string, params json.Value, content string) (json.Value, string) {
	if !isCodeTemplate(templateCode) {
		return params, content
	}
	value := params.Get(codeParam)
	if value.IsNull() {
		return params, content
	}
	if text := value.JavaString(); text != "" && text != MaskedValue {
		content = strings.ReplaceAll(content, text, MaskedValue)
	}
	return params.With(codeParam, json.StringOf(MaskedValue)), content
}

// decodeTemplateParams 读取短信日志的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。
func decodeTemplateParams(text *string) (json.Value, error) {
	if text == nil || !db.HasText(*text) {
		return json.Value{}, nil
	}
	value, err := json.Parse([]byte(*text), 0)
	if err != nil {
		return json.Value{}, err
	}
	if !value.IsNull() && value.Kind() != json.Object {
		return json.Value{}, errors.New("system_sms_log.template_params 不是 JSON 对象")
	}
	return value, nil
}

// Handler 管理后台 - 短信渠道、模板、日志与回调。
type Handler struct {
	service *Service
	users   UserLookup
	dicts   dict.DictAPI
}

// NewHandler 构造短信 handler；users 用于测试发送时按用户编号取手机号，dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, users UserLookup, dicts dict.DictAPI) *Handler {
	return &Handler{service: service, users: users, dicts: dicts}
}

// Register 登记路由。精简列表另有 `simple-list` 别名。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/sms-channel/create", web.RequirePermission("system:sms-channel:create"), h.createChannel, web.JSONBody[SmsChannelSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/sms-channel/update", web.RequirePermission("system:sms-channel:update"), h.updateChannel, web.JSONBody[SmsChannelSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/sms-channel/delete", web.RequirePermission("system:sms-channel:delete"), h.deleteChannel, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/sms-channel/delete-list", web.RequirePermission("system:sms-channel:delete"), h.deleteChannelList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/sms-channel/get", web.RequirePermission("system:sms-channel:query"), h.getChannel, web.QueryParam("id", "integer", true), web.Result[SmsChannelRespVO]())
	routes.Handle(http.MethodGet, "/system/sms-channel/page", web.RequirePermission("system:sms-channel:query"), h.channelPage,
		web.PageParams(),
		web.QueryParam("status", "integer", false),
		web.QueryParam("signature", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[SmsChannelRespVO]]())
	routes.Handle(http.MethodGet, "/system/sms-channel/list-all-simple", web.Authenticated, h.simpleChannelList, web.Result[[]SmsChannelSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/sms-channel/simple-list", web.Authenticated, h.simpleChannelList, web.Result[[]SmsChannelSimpleRespVO]())

	routes.Handle(http.MethodPost, "/system/sms-template/create", web.RequirePermission("system:sms-template:create"), h.createTemplate, web.JSONBody[SmsTemplateSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/sms-template/update", web.RequirePermission("system:sms-template:update"), h.updateTemplate, web.JSONBody[SmsTemplateSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/sms-template/delete", web.RequirePermission("system:sms-template:delete"), h.deleteTemplate, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/sms-template/delete-list", web.RequirePermission("system:sms-template:delete"), h.deleteTemplateList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/sms-template/get", web.RequirePermission("system:sms-template:query"), h.getTemplate, web.QueryParam("id", "integer", true), web.Result[SmsTemplateRespVO]())
	routes.Handle(http.MethodGet, "/system/sms-template/page", web.RequirePermission("system:sms-template:query"), h.templatePage,
		web.PageParams(),
		web.QueryParam("type", "integer", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("code", "string", false),
		web.QueryParam("content", "string", false),
		web.QueryParam("apiTemplateId", "string", false),
		web.QueryParam("channelId", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[SmsTemplateRespVO]]())
	routes.Handle(http.MethodGet, "/system/sms-template/export-excel", web.RequirePermission("system:sms-template:export"), h.exportTemplate,
		web.PageParams(),
		web.QueryParam("type", "integer", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("code", "string", false),
		web.QueryParam("content", "string", false),
		web.QueryParam("apiTemplateId", "string", false),
		web.QueryParam("channelId", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/sms-template/list-all-simple", web.Authenticated, h.simpleTemplateList, web.Result[[]SmsTemplateSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/sms-template/simple-list", web.Authenticated, h.simpleTemplateList, web.Result[[]SmsTemplateSimpleRespVO]())
	routes.Handle(http.MethodPost, "/system/sms-template/send-sms", web.RequirePermission("system:sms-template:send-sms"), h.sendSms, web.JSONBody[SmsTemplateSendReqVO](), web.Result[web.Long]())

	routes.Handle(http.MethodGet, "/system/sms-log/page", web.RequirePermission("system:sms-log:query"), h.logPage,
		web.PageParams(),
		web.QueryParam("channelId", "integer", false),
		web.QueryParam("templateId", "integer", false),
		web.QueryParam("mobile", "string", false),
		web.QueryParam("sendStatus", "integer", false),
		web.QueryParam("sendTime", "[]string", false),
		web.QueryParam("receiveStatus", "integer", false),
		web.QueryParam("receiveTime", "[]string", false),
		web.Result[web.PageResult[SmsLogRespVO]]())
	routes.Handle(http.MethodGet, "/system/sms-log/get", web.RequirePermission("system:sms-log:query"), h.getLog, web.QueryParam("id", "integer", true), web.Result[SmsLogRespVO]())
	routes.Handle(http.MethodGet, "/system/sms-log/export-excel", web.RequirePermission("system:sms-log:export"), h.exportLog,
		web.PageParams(),
		web.QueryParam("channelId", "integer", false),
		web.QueryParam("templateId", "integer", false),
		web.QueryParam("mobile", "string", false),
		web.QueryParam("sendStatus", "integer", false),
		web.QueryParam("sendTime", "[]string", false),
		web.QueryParam("receiveStatus", "integer", false),
		web.QueryParam("receiveTime", "[]string", false),
		excel.Download())

	routes.Handle(http.MethodPost, "/system/sms/callback/aliyun", web.PermitAllTenantIgnore, h.callback(enums.SmsChannelAliyun, false), web.RawBody(false), web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/sms/callback/tencent", web.PermitAllTenantIgnore, h.callback(enums.SmsChannelTencent, false), web.RawBody(false), web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/sms/callback/huawei", web.PermitAllTenantIgnore, h.callback(enums.SmsChannelHuawei, true), web.RawBody(true), web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/sms/callback/qiniu", web.PermitAllTenantIgnore, h.callback(enums.SmsChannelQiniu, true), web.RawBody(true), web.Result[bool]())
}

func (h *Handler) createChannel(c *gin.Context) {
	req, err := web.Bind[SmsChannelSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateSmsChannel(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateChannel(c *gin.Context) {
	req, err := web.Bind[SmsChannelSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateSmsChannel(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteChannel(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSmsChannel(c.Request.Context(), web.Operator(c), id))
}

func (h *Handler) deleteChannelList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSmsChannelList(c.Request.Context(), web.Operator(c), ids.Values)) // null 成员匹配不到行
}

func (h *Handler) getChannel(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetSmsChannel(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*SmsChannelRespVO](c, nil, err)
		return
	}
	resp := ChannelRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) channelPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &SmsChannelPageReqVO{
		Page: b.Page(true), Status: b.Int("status"), Signature: b.String("signature"), CreateTime: b.TimeRange("createTime", web.FormatThenSchema),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetSmsChannelPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simpleChannelList(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetSmsChannelList(c.Request.Context())
	web.Respond(c, web.MapList(rows, func(row model.SmsChannel) SmsChannelSimpleRespVO {
		return SmsChannelSimpleRespVO{ID: web.Long(row.ID), Signature: row.Signature, Code: row.Code}
	}), err)
}

func (h *Handler) createTemplate(c *gin.Context) {
	req, err := web.Bind[SmsTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateSmsTemplate(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateTemplate(c *gin.Context) {
	req, err := web.Bind[SmsTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateSmsTemplate(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteTemplate(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSmsTemplate(c.Request.Context(), web.Operator(c), id))
}

func (h *Handler) deleteTemplateList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSmsTemplateList(c.Request.Context(), web.Operator(c), ids.Values))
}

func (h *Handler) getTemplate(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetSmsTemplate(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*SmsTemplateRespVO](c, nil, err)
		return
	}
	resp, err := TemplateRespOf(*row)
	web.Respond(c, &resp, err)
}

// bindTemplatePage 绑定 SmsTemplatePageReqVO（@Valid），再做权限校验。
func bindTemplatePage(c *gin.Context) (*SmsTemplatePageReqVO, error) {
	b := web.BindQuery(c)
	req := &SmsTemplatePageReqVO{
		Page: b.Page(true), Type: b.Int("type"), Status: b.Int("status"), Code: b.String("code"),
		Content: b.String("content"), APITemplateID: b.String("apiTemplateId"), ChannelID: b.Long("channelId"),
		CreateTime: b.TimeRange("createTime", web.FormatThenSchema),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) templatePage(c *gin.Context) {
	req, err := bindTemplatePage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetSmsTemplatePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simpleTemplateList(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetSmsTemplateListByStatus(c.Request.Context(), commonenums.StatusEnable)
	web.Respond(c, web.MapList(rows, func(row model.SmsTemplate) SmsTemplateSimpleRespVO {
		return SmsTemplateSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, Code: row.Code}
	}), err)
}

// sendSms SmsTemplateController#sendSms：按管理员发送，userId 为 null。
func (h *Handler) sendSms(c *gin.Context) {
	req, err := web.Bind[SmsTemplateSendReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.SendSingleSmsToAdmin(c.Request.Context(), web.Operator(c), *req.Mobile, nil, h.users,
		*req.TemplateCode, req.TemplateParams)
	web.Respond(c, web.Long(id), err)
}

// bindLogPage 绑定 SmsLogPageReqVO（@Valid），再做权限校验。
func bindLogPage(c *gin.Context) (*SmsLogPageReqVO, error) {
	b := web.BindQuery(c)
	req := &SmsLogPageReqVO{
		Page: b.Page(true), ChannelID: b.Long("channelId"), TemplateID: b.Long("templateId"), Mobile: b.String("mobile"),
		SendStatus: b.Int("sendStatus"), SendTime: b.TimeRange("sendTime", web.FormatThenSchema), ReceiveStatus: b.Int("receiveStatus"),
		ReceiveTime: b.TimeRange("receiveTime", web.FormatThenSchema),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) logPage(c *gin.Context) {
	req, err := bindLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetSmsLogPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) getLog(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetSmsLog(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*SmsLogRespVO](c, nil, err)
		return
	}
	resp, err := LogRespOf(*row)
	web.Respond(c, &resp, err)
}

// callbackBodyLimit 回调请求体的上限。
const callbackBodyLimit = 2 << 20

// callback SmsCallbackController：阿里云、腾讯云用 ServletUtils.getBody（空请求体按空串交给解析，解析失败为系统异常）；
// 华为云、七牛云用 `@RequestBody String`（空请求体报「请求参数类型错误: request body 缺失」）。表单 POST 的请求体已由
// API 日志按参数表读走（Java 的 ApiAccessLogFilter 同样先取参数）：`@RequestBody` 读到按参数表重新拼成的请求体
// （web.FormPostBody），getBody 读到空串。
func (h *Handler) callback(channelCode string, requiredBody bool) gin.HandlerFunc {
	return func(c *gin.Context) {
		if form, ok := web.FormPostBody(c); ok {
			var err error
			if !requiredBody {
				form = ""
			} else if form == "" {
				err = exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
			}
			if err == nil {
				err = h.service.ReceiveSmsStatus(c.Request.Context(), channelCode, form)
			}
			web.RespondTrue(c, err)
			return
		}
		body, err := io.ReadAll(io.LimitReader(c.Request.Body, callbackBodyLimit+1))
		if err == nil && len(body) > callbackBodyLimit {
			err = exception.Of(exception.BadRequest.Code, "请求体过大，请调整后重试")
		}
		if err == nil && requiredBody && len(body) == 0 {
			err = exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
		}
		if err == nil {
			err = h.service.ReceiveSmsStatus(c.Request.Context(), channelCode, string(body))
		}
		web.RespondTrue(c, err)
	}
}
