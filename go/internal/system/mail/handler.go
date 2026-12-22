package mail

import (
	"context"
	"errors"
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

// MailAccountSaveReqVO 管理后台 - 邮箱账号创建/修改 Request VO。
type MailAccountSaveReqVO struct {
	ID             *int64  `json:"id"`
	Mail           *string `json:"mail" validate:"required,email" msg:"required=邮箱不能为空;email=必须是 Email 格式"`
	Username       *string `json:"username" validate:"required" msg:"required=用户名不能为空"`
	Password       *string `json:"password" validate:"required" msg:"required=密码必填"`
	Host           *string `json:"host" validate:"required" msg:"required=SMTP 服务器域名不能为空"`
	Port           *int32  `json:"port" validate:"required" msg:"required=SMTP 服务器端口不能为空"`
	SslEnable      *bool   `json:"sslEnable" validate:"required" msg:"required=是否开启 ssl 必填"`
	StarttlsEnable *bool   `json:"starttlsEnable" validate:"required" msg:"required=是否开启 starttls 必填"`
	Timeout        *int32  `json:"timeout" validate:"required,min=0,max=65535" msg:"required=SMTP 读取超时不能为空;min=SMTP 读取超时不能小于 0;max=SMTP 读取超时不能大于 65535"`
}

// MailAccountPageReqVO 管理后台 - 邮箱账号分页 Request VO（@Valid）。
type MailAccountPageReqVO struct {
	Page     web.PageParam
	Mail     *string
	Username *string
}

// MailAccountRespVO 管理后台 - 邮箱账号 Response VO（含明文密码，同 Java）。
type MailAccountRespVO struct {
	ID             web.Long `json:"id"`
	Mail           string   `json:"mail"`
	Username       string   `json:"username"`
	Password       string   `json:"password"`
	Host           string   `json:"host"`
	Port           int      `json:"port"`
	SslEnable      bool     `json:"sslEnable"`
	StarttlsEnable bool     `json:"starttlsEnable"`
	Timeout        int      `json:"timeout"`
	CreateTime     web.Time `json:"createTime"`
}

// AccountRespOf MailAccountDO 转 MailAccountRespVO。
func AccountRespOf(row model.MailAccount) MailAccountRespVO {
	return MailAccountRespVO{
		ID: web.Long(row.ID), Mail: row.Mail, Username: row.Username, Password: row.Password, Host: row.Host,
		Port: row.Port, SslEnable: bool(row.SslEnable), StarttlsEnable: bool(row.StarttlsEnable), Timeout: row.Timeout,
		CreateTime: web.Time(row.CreateTime),
	}
}

// MailAccountSimpleRespVO 管理后台 - 邮箱账号的精简 Response VO。
type MailAccountSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Mail string   `json:"mail"`
}

// MailTemplateSaveReqVO 管理后台 - 邮件模版创建/修改 Request VO。
type MailTemplateSaveReqVO struct {
	ID        *int64  `json:"id"`
	Name      *string `json:"name" validate:"required" msg:"required=名称不能为空"`
	Code      *string `json:"code" validate:"required" msg:"required=模版编号不能为空"`
	AccountID *int64  `json:"accountId" validate:"required" msg:"required=发送的邮箱账号编号不能为空"`
	Nickname  *string `json:"nickname"`
	Title     *string `json:"title" validate:"notempty" msg:"notempty=标题不能为空"`
	Content   *string `json:"content" validate:"notempty" msg:"notempty=内容不能为空"`
	Status    *int32  `json:"status" validate:"required" msg:"required=状态不能为空"`
	Remark    *string `json:"remark"`
}

// MailTemplatePageReqVO 管理后台 - 邮件模版分页 Request VO（@Valid）。
type MailTemplatePageReqVO struct {
	Page       web.PageParam
	Status     *int32
	Code       *string
	Name       *string
	AccountID  *int64
	CreateTime web.TimeRange
}

// MailTemplateRespVO 管理后台 - 邮件模版 Response VO。
type MailTemplateRespVO struct {
	ID         web.Long         `json:"id"`
	Name       string           `json:"name"`
	Code       string           `json:"code"`
	AccountID  web.Long         `json:"accountId"`
	Nickname   *string          `json:"nickname"`
	Title      string           `json:"title"`
	Content    string           `json:"content"`
	Params     notify.ParamList `json:"params"`
	Status     int              `json:"status"`
	Remark     *string          `json:"remark"`
	CreateTime web.Time         `json:"createTime"`
}

// TemplateRespOf MailTemplateDO 转 MailTemplateRespVO：params 列不是字符串数组时报错（JacksonTypeHandler 解析失败）。
func TemplateRespOf(row model.MailTemplate) (MailTemplateRespVO, error) {
	params, err := notify.DecodeParams(row.Params)
	if err != nil {
		return MailTemplateRespVO{}, err
	}
	return MailTemplateRespVO{
		ID: web.Long(row.ID), Name: row.Name, Code: row.Code, AccountID: web.Long(row.AccountID), Nickname: row.Nickname,
		Title: row.Title, Content: row.Content, Params: params, Status: row.Status, Remark: row.Remark,
		CreateTime: web.Time(row.CreateTime),
	}, nil
}

// MailTemplateSimpleRespVO 管理后台 - 邮件模版的精简 Response VO。
type MailTemplateSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
	Code string   `json:"code"`
}

// MailTemplateSendReqVO 管理后台 - 邮件发送 Req VO。
type MailTemplateSendReqVO struct {
	ToMails        []*string  `json:"toMails" validate:"notempty" msg:"notempty=接收邮箱不能为空"`
	CcMails        []*string  `json:"ccMails"`
	BccMails       []*string  `json:"bccMails"`
	TemplateCode   *string    `json:"templateCode" validate:"required" msg:"required=模板编码不能为空"`
	TemplateParams json.Value `json:"templateParams"`
}

// MailLogPageReqVO 管理后台 - 邮箱日志分页 Request VO（@Valid）。
type MailLogPageReqVO struct {
	Page       web.PageParam
	UserID     *int64
	UserType   *int32
	ToMail     *string
	AccountID  *int64
	TemplateID *int64
	SendStatus *int32
	SendTime   web.TimeRange
}

// MailLogRespVO 管理后台 - 邮件日志 Response VO。收件人列按 StrUtil.splitTrim 拆分，templateParams 按库里的 JSON 读回。
type MailLogRespVO struct {
	ID               web.Long   `json:"id"`
	UserID           *web.Long  `json:"userId"`
	UserType         *int       `json:"userType"`
	ToMails          []string   `json:"toMails"`
	CcMails          []string   `json:"ccMails"`
	BccMails         []string   `json:"bccMails"`
	AccountID        web.Long   `json:"accountId"`
	FromMail         string     `json:"fromMail"`
	TemplateID       web.Long   `json:"templateId"`
	TemplateCode     string     `json:"templateCode"`
	TemplateNickname *string    `json:"templateNickname"`
	TemplateTitle    string     `json:"templateTitle"`
	TemplateContent  string     `json:"templateContent"`
	TemplateParams   json.Value `json:"templateParams"`
	SendStatus       int        `json:"sendStatus"`
	SendTime         *web.Time  `json:"sendTime"`
	SendMessageID    *string    `json:"sendMessageId"`
	SendException    *string    `json:"sendException"`
	CreateTime       web.Time   `json:"createTime"`
}

// splitMails StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、去掉首尾空白并丢弃空项（StrUtil.splitTrim）。
func splitMails(text *string) []string {
	if text == nil {
		return nil
	}
	list := []string{}
	for _, item := range strings.Split(*text, ",") {
		if item = str.Trim(item); item != "" {
			list = append(list, item)
		}
	}
	return list
}

// decodeTemplateParams 读取邮件日志的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。
func decodeTemplateParams(text *string) (json.Value, error) {
	if text == nil || !db.HasText(*text) {
		return json.Value{}, nil
	}
	value, err := json.Parse([]byte(*text), 0)
	if err != nil {
		return json.Value{}, err
	}
	if !value.IsNull() && value.Kind() != json.Object {
		return json.Value{}, errors.New("system_mail_log.template_params 不是 JSON 对象")
	}
	return value, nil
}

// LogRespOf MailLogDO 转 MailLogRespVO。
func LogRespOf(row model.MailLog) (MailLogRespVO, error) {
	params, err := decodeTemplateParams(row.TemplateParams)
	if err != nil {
		return MailLogRespVO{}, err
	}
	return MailLogRespVO{
		ID: web.Long(row.ID), UserID: web.LongPtr(row.UserID), UserType: row.UserType, ToMails: splitMails(row.ToMails),
		CcMails: splitMails(row.CcMails), BccMails: splitMails(row.BccMails), AccountID: web.Long(row.AccountID),
		FromMail: row.FromMail, TemplateID: web.Long(row.TemplateID), TemplateCode: row.TemplateCode,
		TemplateNickname: row.TemplateNickname, TemplateTitle: row.TemplateTitle, TemplateContent: row.TemplateContent,
		TemplateParams: params, SendStatus: row.SendStatus, SendTime: web.TimePtr(row.SendTime),
		SendMessageID: row.SendMessageID, SendException: row.SendException, CreateTime: web.Time(row.CreateTime),
	}, nil
}

// UserGetter 按租户读取管理员（不套数据权限）。
type UserGetter func(ctx context.Context, scope tenant.Scope, id int64) (*model.AdminUser, error)

// Handler 管理后台 - 邮箱账号、邮件模版、邮件日志。
type Handler struct {
	service *Service
	users   UserGetter
}

// NewHandler 构造邮件 handler；users 用于发送时取当前管理员的邮箱。
func NewHandler(service *Service, users UserGetter) *Handler {
	return &Handler{service: service, users: users}
}

// Register 登记路由。精简列表另有 `simple-list` 别名。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/mail-account/create", web.RequirePermission("system:mail-account:create"), h.createAccount, web.JSONBody[MailAccountSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/mail-account/update", web.RequirePermission("system:mail-account:update"), h.updateAccount, web.JSONBody[MailAccountSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/mail-account/delete", web.RequirePermission("system:mail-account:delete"), h.deleteAccount, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/mail-account/delete-list", web.RequirePermission("system:mail-account:delete"), h.deleteAccountList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/mail-account/get", web.RequirePermission("system:mail-account:query"), h.getAccount, web.QueryParam("id", "integer", true), web.Result[MailAccountRespVO]())
	routes.Handle(http.MethodGet, "/system/mail-account/page", web.RequirePermission("system:mail-account:query"), h.accountPage,
		web.PageParams(),
		web.QueryParam("mail", "string", false),
		web.QueryParam("username", "string", false),
		web.Result[web.PageResult[MailAccountRespVO]]())
	routes.Handle(http.MethodGet, "/system/mail-account/list-all-simple", web.Authenticated, h.simpleAccountList, web.Result[[]MailAccountSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/mail-account/simple-list", web.Authenticated, h.simpleAccountList, web.Result[[]MailAccountSimpleRespVO]())

	routes.Handle(http.MethodPost, "/system/mail-template/create", web.RequirePermission("system:mail-template:create"), h.createTemplate, web.JSONBody[MailTemplateSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/mail-template/update", web.RequirePermission("system:mail-template:update"), h.updateTemplate, web.JSONBody[MailTemplateSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/mail-template/delete", web.RequirePermission("system:mail-template:delete"), h.deleteTemplate, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/mail-template/delete-list", web.RequirePermission("system:mail-template:delete"), h.deleteTemplateList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/mail-template/get", web.RequirePermission("system:mail-template:query"), h.getTemplate, web.QueryParam("id", "integer", true), web.Result[MailTemplateRespVO]())
	routes.Handle(http.MethodGet, "/system/mail-template/page", web.RequirePermission("system:mail-template:query"), h.templatePage,
		web.PageParams(),
		web.QueryParam("status", "integer", false),
		web.QueryParam("code", "string", false),
		web.QueryParam("name", "string", false),
		web.QueryParam("accountId", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[MailTemplateRespVO]]())
	routes.Handle(http.MethodGet, "/system/mail-template/list-all-simple", web.Authenticated, h.simpleTemplateList, web.Result[[]MailTemplateSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/mail-template/simple-list", web.Authenticated, h.simpleTemplateList, web.Result[[]MailTemplateSimpleRespVO]())
	routes.Handle(http.MethodPost, "/system/mail-template/send-mail", web.RequirePermission("system:mail-template:send-mail"), h.sendMail, web.JSONBody[MailTemplateSendReqVO](), web.Result[web.Long]())

	routes.Handle(http.MethodGet, "/system/mail-log/page", web.RequirePermission("system:mail-log:query"), h.logPage,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("toMail", "string", false),
		web.QueryParam("accountId", "integer", false),
		web.QueryParam("templateId", "integer", false),
		web.QueryParam("sendStatus", "integer", false),
		web.QueryParam("sendTime", "[]string", false),
		web.Result[web.PageResult[MailLogRespVO]]())
	routes.Handle(http.MethodGet, "/system/mail-log/get", web.RequirePermission("system:mail-log:query"), h.getLog, web.QueryParam("id", "integer", true), web.Result[MailLogRespVO]())
}

func (h *Handler) createAccount(c *gin.Context) {
	req, err := web.Bind[MailAccountSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateMailAccount(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateAccount(c *gin.Context) {
	req, err := web.Bind[MailAccountSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateMailAccount(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteAccount(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteMailAccount(c.Request.Context(), web.Operator(c), id))
}

func (h *Handler) deleteAccountList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteMailAccountList(c.Request.Context(), web.Operator(c), ids.Values)) // null 成员匹配不到行
}

func (h *Handler) getAccount(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetMailAccount(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*MailAccountRespVO](c, nil, err)
		return
	}
	resp := AccountRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) accountPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &MailAccountPageReqVO{Page: b.Page(true), Mail: b.String("mail"), Username: b.String("username")}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetMailAccountPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simpleAccountList(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetMailAccountList(c.Request.Context())
	web.Respond(c, web.MapList(rows, func(row model.MailAccount) MailAccountSimpleRespVO {
		return MailAccountSimpleRespVO{ID: web.Long(row.ID), Mail: row.Mail}
	}), err)
}

func (h *Handler) createTemplate(c *gin.Context) {
	req, err := web.Bind[MailTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateMailTemplate(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateTemplate(c *gin.Context) {
	req, err := web.Bind[MailTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateMailTemplate(c.Request.Context(), web.Operator(c), req))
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
	web.RespondTrue(c, h.service.DeleteMailTemplate(c.Request.Context(), web.Operator(c), id))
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
	web.RespondTrue(c, h.service.DeleteMailTemplateList(c.Request.Context(), web.Operator(c), ids.Values))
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
	row, err := h.service.GetMailTemplate(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*MailTemplateRespVO](c, nil, err)
		return
	}
	resp, err := TemplateRespOf(*row)
	web.Respond(c, &resp, err)
}

func (h *Handler) templatePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &MailTemplatePageReqVO{
		Page: b.Page(true), Status: b.Int("status"), Code: b.String("code"), Name: b.String("name"),
		AccountID: b.Long("accountId"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetMailTemplatePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simpleTemplateList(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetMailTemplateListByStatus(c.Request.Context(), enums.StatusEnable)
	web.Respond(c, web.MapList(rows, func(row model.MailTemplate) MailTemplateSimpleRespVO {
		return MailTemplateSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, Code: row.Code}
	}), err)
}

// sendMail MailTemplateController#sendMail：按当前管理员发送（getLoginUserId），管理员的邮箱按请求租户读取、不套数据权限。
func (h *Handler) sendMail(c *gin.Context) {
	req, err := web.Bind[MailTemplateSendReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	var userID *int64
	if user := web.LoginUser(c); user != nil {
		id := user.ID
		userID = &id
	}
	var lookup UserMailLookup
	if h.users != nil {
		ts, err := web.TenantScope(c)
		if err != nil {
			web.Fail(c, err)
			return
		}
		lookup = func(ctx context.Context, id int64, userType int) (*string, error) {
			if userType != enums.UserTypeAdmin { // 会员不在首版范围内
				return nil, nil
			}
			found, err := h.users(ctx, ts, id)
			if err != nil || found == nil {
				return nil, err
			}
			return found.Email, nil
		}
	}
	id, err := h.service.SendSingleMailToAdmin(c.Request.Context(), web.Operator(c), userID, lookup, req.ToMails, req.CcMails,
		req.BccMails, *req.TemplateCode, req.TemplateParams)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) logPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &MailLogPageReqVO{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"), ToMail: b.String("toMail"),
		AccountID: b.Long("accountId"), TemplateID: b.Long("templateId"), SendStatus: b.Int("sendStatus"),
		SendTime: b.TimeRange("sendTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetMailLogPage(c.Request.Context(), req)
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
	row, err := h.service.GetMailLog(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*MailLogRespVO](c, nil, err)
		return
	}
	resp, err := LogRespOf(*row)
	web.Respond(c, &resp, err)
}
