package notice

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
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

// Handler 管理后台 - 通知公告。
type Handler struct {
	service *Service
}

// NewHandler 构造通知公告 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。推送在 WebSocket、SSE 阶段实现。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/notice/create", web.RequirePermission("system:notice:create"), h.create)
	routes.Handle(http.MethodPut, "/system/notice/update", web.RequirePermission("system:notice:update"), h.update)
	routes.Handle(http.MethodDelete, "/system/notice/delete", web.RequirePermission("system:notice:delete"), h.delete)
	routes.Handle(http.MethodDelete, "/system/notice/delete-list", web.RequirePermission("system:notice:delete"), h.deleteList)
	routes.Handle(http.MethodGet, "/system/notice/page", web.RequirePermission("system:notice:query"), h.page)
	routes.Handle(http.MethodGet, "/system/notice/get", web.RequirePermission("system:notice:query"), h.get)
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
