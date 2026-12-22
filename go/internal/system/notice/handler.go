package notice

import (
	"errors"
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/system/model"
)

// NoticeSaveReqVO 管理后台 - 通知公告创建/修改 Request VO。
type NoticeSaveReqVO struct {
	ID      *int64  `json:"id"`
	Title   *string `json:"title" validate:"notblank,length=0-50" msg:"notblank=公告标题不能为空;length=公告标题不能超过50个字符"`
	Type    *int32  `json:"type" validate:"required" msg:"required=公告类型不能为空"`
	Content *string `json:"content"`
	Status  *int32  `json:"status"`
}

// NoticePageReqVO 管理后台 - 通知公告分页 Request VO（@Validated）。
type NoticePageReqVO struct {
	Page   web.PageParam
	Title  *string
	Status *int32
}

// NoticeRespVO 管理后台 - 通知公告信息 Response VO。
type NoticeRespVO struct {
	ID         web.Long `json:"id"`
	Title      string   `json:"title"`
	Type       int      `json:"type"`
	Content    *string  `json:"content"`
	Status     *int     `json:"status"`
	CreateTime web.Time `json:"createTime"`
}

// RespOf NoticeDO 转 NoticeRespVO。
func RespOf(row model.Notice) NoticeRespVO {
	return NoticeRespVO{
		ID: web.Long(row.ID), Title: row.Title, Type: row.Type, Content: row.Content, Status: row.Status,
		CreateTime: web.Time(row.CreateTime),
	}
}

// noticePushContent 推送的公告（NoticeDO 经 Spring ObjectMapper 序列化：Jackson 先输出父类 BaseDO 的字段，
// 属性顺序经 output/go/notice-json-probe 实跑核对）。查到的行都未删除，deleted 恒为 false。
type noticePushContent struct {
	CreateTime web.Time `json:"createTime"`
	UpdateTime web.Time `json:"updateTime"`
	Creator    *string  `json:"creator"`
	Updater    *string  `json:"updater"`
	Deleted    bool     `json:"deleted"`
	ID         web.Long `json:"id"`
	Title      string   `json:"title"`
	Type       int      `json:"type"`
	Content    *string  `json:"content"`
	Status     *int     `json:"status"`
}

// 推送方式（NoticeController.TRANSPORT_WEBSOCKET、TRANSPORT_SSE），区分大小写。
const (
	transportWebSocket = "WEBSOCKET"
	transportSSE       = "SSE"
)

// errNoticeNull hutool Assert.notNull 抛出的 IllegalArgumentException，按系统异常返回。
var errNoticeNull = errors.New("公告不能为空")

// Handler 管理后台 - 通知公告。
type Handler struct {
	service   *Service
	webSocket api.WebSocketSenderAPI
	sse       api.SseSenderAPI
}

// NewHandler 构造通知公告 handler。
func NewHandler(service *Service, webSocket api.WebSocketSenderAPI, sse api.SseSenderAPI) *Handler {
	return &Handler{service: service, webSocket: webSocket, sse: sse}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/notice/create", web.RequirePermission("system:notice:create"), h.create, web.JSONBody[NoticeSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/notice/update", web.RequirePermission("system:notice:update"), h.update, web.JSONBody[NoticeSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/notice/delete", web.RequirePermission("system:notice:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/notice/delete-list", web.RequirePermission("system:notice:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/notice/page", web.RequirePermission("system:notice:query"), h.page,
		web.PageParams(),
		web.QueryParam("title", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[NoticeRespVO]]())
	routes.Handle(http.MethodGet, "/system/notice/get", web.RequirePermission("system:notice:query"), h.get, web.QueryParam("id", "integer", true), web.Result[NoticeRespVO]())
	routes.Handle(http.MethodPost, "/system/notice/push", web.RequirePermission("system:notice:update"), h.push,
		web.QueryParam("id", "integer", true),
		web.QueryParam("transport", "string", false),
		web.Result[bool]())
}

// push NoticeController#push：按 transport 经 WebSocket 或 SSE 发给当前租户全部在线的管理员。先查公告（不存在按
// 系统异常），再判断推送方式；没有事务，查到即同步发送。
func (h *Handler) push(c *gin.Context) {
	params := web.ParamsOf(c)
	id, err := params.RequiredLong("id")
	if err != nil {
		web.Fail(c, err)
		return
	}
	transport := params.DefaultString("transport", transportWebSocket)
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetNotice(c.Request.Context(), ts, id)
	if err == nil && row == nil {
		err = errNoticeNull
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	content := noticePushContent{
		CreateTime: web.Time(row.CreateTime), UpdateTime: web.Time(row.UpdateTime), Creator: row.Creator, Updater: row.Updater,
		ID: web.Long(row.ID), Title: row.Title, Type: row.Type, Content: row.Content, Status: row.Status,
	}
	// 发送时的租户即请求的租户（TenantContextHolder）
	var tenantID *int64
	if value, ok := ts.ID(); ok {
		tenantID = &value
	}
	switch transport {
	case transportSSE:
		err = h.sse.SendObject(tenantID, enums.UserTypeAdmin, "notice-push", content)
	case transportWebSocket:
		err = h.webSocket.SendObject(tenantID, enums.UserTypeAdmin, "notice-push", content)
	default:
		err = exception.Of(exception.BadRequest.Code, "推送方式必须是 WEBSOCKET 或 SSE")
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, true)
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[NoticeSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateNotice(c.Request.Context(), ts, web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[NoticeSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateNotice(c.Request.Context(), ts, web.Operator(c), req))
}

func (h *Handler) delete(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteNotice(c.Request.Context(), ts, id, web.Operator(c)))
}

func (h *Handler) deleteList(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteNoticeList(c.Request.Context(), ts, ids.Values, web.Operator(c))) // null 成员匹配不到行
}

func (h *Handler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &NoticePageReqVO{Page: b.Page(true), Title: b.String("title"), Status: b.Int("status")}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetNoticePage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}

func (h *Handler) get(c *gin.Context) {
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
	row, err := h.service.GetNotice(c.Request.Context(), ts, id)
	if err != nil || row == nil {
		web.Respond[*NoticeRespVO](c, nil, err)
		return
	}
	resp := RespOf(*row)
	web.Respond(c, &resp, nil)
}
