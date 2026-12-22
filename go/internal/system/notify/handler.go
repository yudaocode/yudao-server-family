package notify

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// NotifyTemplateSaveReqVO 管理后台 - 站内信模版创建/修改 Request VO。
type NotifyTemplateSaveReqVO struct {
	ID       *int64  `json:"id"`
	Name     *string `json:"name" validate:"notempty" msg:"notempty=模版名称不能为空"`
	Code     *string `json:"code" validate:"required" msg:"required=模版编码不能为空"`
	Type     *int32  `json:"type" validate:"required" msg:"required=模版类型不能为空"`
	Nickname *string `json:"nickname" validate:"notempty" msg:"notempty=发送人名称不能为空"`
	Content  *string `json:"content" validate:"notempty" msg:"notempty=模版内容不能为空"`
	Status   *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=状态必须是 [0, 1]"`
	Remark   *string `json:"remark"`
}

// NotifyTemplatePageReqVO 管理后台 - 站内信模版分页 Request VO（@Valid）。
type NotifyTemplatePageReqVO struct {
	Page       web.PageParam
	Code       *string
	Name       *string
	Status     *int32
	CreateTime web.TimeRange
}

// NotifyTemplateRespVO 管理后台 - 站内信模版 Response VO。
type NotifyTemplateRespVO struct {
	ID         web.Long  `json:"id"`
	Name       string    `json:"name"`
	Code       string    `json:"code"`
	Type       int       `json:"type"`
	Nickname   string    `json:"nickname"`
	Content    string    `json:"content"`
	Params     ParamList `json:"params"`
	Status     int       `json:"status"`
	Remark     *string   `json:"remark"`
	CreateTime web.Time  `json:"createTime"`
}

// TemplateRespOf NotifyTemplateDO 转 NotifyTemplateRespVO：params 列不是字符串数组时报错（Java JacksonTypeHandler 解析失败）。
func TemplateRespOf(row model.NotifyTemplate) (NotifyTemplateRespVO, error) {
	params, err := DecodeParams(row.Params)
	if err != nil {
		return NotifyTemplateRespVO{}, err
	}
	return NotifyTemplateRespVO{
		ID: web.Long(row.ID), Name: row.Name, Code: row.Code, Type: row.Type, Nickname: row.Nickname, Content: row.Content,
		Params: params, Status: row.Status, Remark: row.Remark, CreateTime: web.Time(row.CreateTime),
	}, nil
}

// NotifyTemplateSimpleRespVO 管理后台 - 站内信模版精简 Response VO。
type NotifyTemplateSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
	Code string   `json:"code"`
}

// NotifyTemplateSendReqVO 管理后台 - 站内信模板的发送 Request VO。
type NotifyTemplateSendReqVO struct {
	UserID         *int64     `json:"userId" validate:"required" msg:"required=用户id不能为空"`
	UserType       *int32     `json:"userType" validate:"required" msg:"required=用户类型不能为空"`
	TemplateCode   *string    `json:"templateCode" validate:"notempty" msg:"notempty=模板编码不能为空"`
	TemplateParams json.Value `json:"templateParams"`
}

// NotifyMessagePageReqVO 管理后台 - 站内信分页 Request VO（@Valid）。
type NotifyMessagePageReqVO struct {
	Page         web.PageParam
	UserID       *int64
	UserType     *int32
	TemplateCode *string
	TemplateType *int32
	CreateTime   web.TimeRange
}

// NotifyMessageMyPageReqVO 管理后台 - 我的站内信分页 Request VO（@Valid）。
type NotifyMessageMyPageReqVO struct {
	Page       web.PageParam
	ReadStatus *bool
	CreateTime web.TimeRange
}

// NotifyMessageRespVO 管理后台 - 站内信 Response VO。templateParams 按库里的 JSON 读回后再写出（yudao ObjectMapper）。
type NotifyMessageRespVO struct {
	ID               web.Long   `json:"id"`
	UserID           web.Long   `json:"userId"`
	UserType         int        `json:"userType"`
	TemplateID       web.Long   `json:"templateId"`
	TemplateCode     string     `json:"templateCode"`
	TemplateNickname string     `json:"templateNickname"`
	TemplateContent  string     `json:"templateContent"`
	TemplateType     int        `json:"templateType"`
	TemplateParams   json.Value `json:"templateParams"`
	ReadStatus       bool       `json:"readStatus"`
	ReadTime         *web.Time  `json:"readTime"`
	CreateTime       web.Time   `json:"createTime"`
}

// MessageRespOf NotifyMessageDO 转 NotifyMessageRespVO：template_params 不是 JSON 对象时报错（JacksonTypeHandler 解析失败）。
func MessageRespOf(row model.NotifyMessage) (NotifyMessageRespVO, error) {
	params, err := decodeTemplateParams(row.TemplateParams)
	if err != nil {
		return NotifyMessageRespVO{}, err
	}
	return NotifyMessageRespVO{
		ID: web.Long(row.ID), UserID: web.Long(row.UserID), UserType: row.UserType, TemplateID: web.Long(row.TemplateID),
		TemplateCode: row.TemplateCode, TemplateNickname: row.TemplateNickname, TemplateContent: row.TemplateContent,
		TemplateType: row.TemplateType, TemplateParams: params, ReadStatus: bool(row.ReadStatus),
		ReadTime: web.TimePtr(row.ReadTime), CreateTime: web.Time(row.CreateTime),
	}, nil
}

func messageResps(rows []model.NotifyMessage) ([]NotifyMessageRespVO, error) {
	list := make([]NotifyMessageRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := MessageRespOf(row)
		if err != nil {
			return nil, err
		}
		list = append(list, resp)
	}
	return list, nil
}

// Handler 管理后台 - 站内信模版与我的站内信。
type Handler struct {
	service *Service
}

// NewHandler 构造站内信 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/notify-template/create", web.RequirePermission("system:notify-template:create"), h.createTemplate, web.JSONBody[NotifyTemplateSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/notify-template/update", web.RequirePermission("system:notify-template:update"), h.updateTemplate, web.JSONBody[NotifyTemplateSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/notify-template/delete", web.RequirePermission("system:notify-template:delete"), h.deleteTemplate, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/notify-template/delete-list", web.RequirePermission("system:notify-template:delete"), h.deleteTemplateList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/notify-template/get", web.RequirePermission("system:notify-template:query"), h.getTemplate, web.QueryParam("id", "integer", true), web.Result[NotifyTemplateRespVO]())
	routes.Handle(http.MethodGet, "/system/notify-template/page", web.RequirePermission("system:notify-template:query"), h.templatePage,
		web.PageParams(),
		web.QueryParam("code", "string", false),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[NotifyTemplateRespVO]]())
	routes.Handle(http.MethodGet, "/system/notify-template/list-all-simple", web.Authenticated, h.simpleTemplateList, web.Result[[]NotifyTemplateSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/notify-template/simple-list", web.Authenticated, h.simpleTemplateList, web.Result[[]NotifyTemplateSimpleRespVO]())
	routes.Handle(http.MethodPost, "/system/notify-template/send-notify", web.RequirePermission("system:notify-template:send-notify"), h.sendNotify, web.JSONBody[NotifyTemplateSendReqVO](), web.Result[web.Long]())

	routes.Handle(http.MethodGet, "/system/notify-message/get", web.RequirePermission("system:notify-message:query"), h.getMessage, web.QueryParam("id", "integer", true), web.Result[NotifyMessageRespVO]())
	routes.Handle(http.MethodGet, "/system/notify-message/page", web.RequirePermission("system:notify-message:query"), h.messagePage,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("templateCode", "string", false),
		web.QueryParam("templateType", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[NotifyMessageRespVO]]())
	routes.Handle(http.MethodGet, "/system/notify-message/my-page", web.Authenticated, h.myMessagePage,
		web.PageParams(),
		web.QueryParam("readStatus", "boolean", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[NotifyMessageRespVO]]())
	routes.Handle(http.MethodPut, "/system/notify-message/update-read", web.Authenticated, h.updateRead, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodPut, "/system/notify-message/update-all-read", web.Authenticated, h.updateAllRead, web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/notify-message/get-unread-list", web.Authenticated, h.unreadList, web.QueryParam("size", "integer", false), web.Result[[]NotifyMessageRespVO]())
	routes.Handle(http.MethodGet, "/system/notify-message/get-unread-count", web.Authenticated, h.unreadCount, web.Result[web.Long]())
}

func (h *Handler) createTemplate(c *gin.Context) {
	req, err := web.Bind[NotifyTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateNotifyTemplate(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateTemplate(c *gin.Context) {
	req, err := web.Bind[NotifyTemplateSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateNotifyTemplate(c.Request.Context(), web.Operator(c), req))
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
	web.RespondTrue(c, h.service.DeleteNotifyTemplate(c.Request.Context(), id, web.Operator(c)))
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
	web.RespondTrue(c, h.service.DeleteNotifyTemplateList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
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
	row, err := h.service.GetNotifyTemplate(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*NotifyTemplateRespVO](c, nil, err)
		return
	}
	resp, err := TemplateRespOf(*row)
	web.Respond(c, &resp, err)
}

func (h *Handler) templatePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &NotifyTemplatePageReqVO{
		Page: b.Page(true), Code: b.String("code"), Name: b.String("name"), Status: b.Int("status"),
		CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetNotifyTemplatePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simpleTemplateList(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetNotifyTemplateListByStatus(c.Request.Context(), enums.StatusEnable)
	web.Respond(c, web.MapList(rows, func(row model.NotifyTemplate) NotifyTemplateSimpleRespVO {
		return NotifyTemplateSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, Code: row.Code}
	}), err)
}

// sendNotify NotifyTemplateController#sendNotify：模板关闭时返回 null。
func (h *Handler) sendNotify(c *gin.Context) {
	req, err := web.Bind[NotifyTemplateSendReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.SendSingleNotify(c.Request.Context(), ts, web.Operator(c), *req.UserID, sendUserType(*req.UserType),
		*req.TemplateCode, req.TemplateParams)
	web.Respond(c, web.LongPtr(id), err)
}

func (h *Handler) getMessage(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetNotifyMessage(c.Request.Context(), ts, id)
	if err != nil || row == nil {
		web.Respond[*NotifyMessageRespVO](c, nil, err)
		return
	}
	resp, err := MessageRespOf(*row)
	web.Respond(c, &resp, err)
}

func (h *Handler) messagePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &NotifyMessagePageReqVO{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"), TemplateCode: b.String("templateCode"),
		TemplateType: b.Int("templateType"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetNotifyMessagePage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}

// currentUser 「我的站内信」各接口：当前登录的管理员（UserTypeEnum.ADMIN）。
func currentUser(c *gin.Context) int64 {
	if user := web.LoginUser(c); user != nil {
		return user.ID
	}
	return 0
}

func (h *Handler) myMessagePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &NotifyMessageMyPageReqVO{Page: b.Page(true), ReadStatus: b.Bool("readStatus"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat)}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetMyNotifyMessagePage(c.Request.Context(), ts, req, currentUser(c), enums.UserTypeAdmin)
	web.Respond(c, resp, err)
}

func (h *Handler) updateRead(c *gin.Context) {
	ids, err := web.IDs(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if ids.Empty() {
		web.Fail(c, ErrReadIDsEmpty)
		return
	}
	web.RespondTrue(c, h.service.UpdateNotifyMessageRead(c.Request.Context(), ts, web.Operator(c), ids.Values, currentUser(c), enums.UserTypeAdmin))
}

func (h *Handler) updateAllRead(c *gin.Context) {
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateAllNotifyMessageRead(c.Request.Context(), ts, web.Operator(c), currentUser(c), enums.UserTypeAdmin))
}

// unreadList `@RequestParam(name = "size", defaultValue = "10") Integer size`：缺省、空串或只有空白时取 10，
// 重复参数的规则见 web.Params.DefaultInt；负数由 selectListLimitN 拒绝（系统异常）。
func (h *Handler) unreadList(c *gin.Context) {
	size, err := web.ParamsOf(c).DefaultInt("size", 10)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	list, err := h.service.GetUnreadNotifyMessageList(c.Request.Context(), ts, currentUser(c), enums.UserTypeAdmin, size)
	web.Respond(c, list, err)
}

func (h *Handler) unreadCount(c *gin.Context) {
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	count, err := h.service.GetUnreadNotifyMessageCount(c.Request.Context(), ts, currentUser(c), enums.UserTypeAdmin)
	web.Respond(c, web.Long(count), err)
}
