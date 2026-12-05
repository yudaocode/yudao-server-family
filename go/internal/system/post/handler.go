package post

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// PostSaveReqVO 管理后台 - 岗位创建/修改 Request VO。
type PostSaveReqVO struct {
	ID     *int64  `json:"id"`
	Name   *string `json:"name" validate:"notblank,length=0-50" msg:"notblank=岗位名称不能为空;length=岗位名称长度不能超过 50 个字符"`
	Code   *string `json:"code" validate:"notblank,length=0-64" msg:"notblank=岗位编码不能为空;length=岗位编码长度不能超过64个字符"`
	Sort   *int32  `json:"sort" validate:"required" msg:"required=显示顺序不能为空"`
	Status *int32  `json:"status" validate:"omitnil,oneof=0 1" msg:"oneof=必须在指定范围 [0, 1]"`
	Remark *string `json:"remark"`
}

// PostPageReqVO 管理后台 - 岗位分页 Request VO（@Validated）。
type PostPageReqVO struct {
	Page   web.PageParam
	Code   *string
	Name   *string
	Status *int32
}

// PostRespVO 管理后台 - 岗位信息 Response VO。
type PostRespVO struct {
	ID         web.Long `json:"id"`
	Name       string   `json:"name"`
	Code       string   `json:"code"`
	Sort       int      `json:"sort"`
	Status     int      `json:"status"`
	Remark     *string  `json:"remark"`
	CreateTime web.Time `json:"createTime"`
}

// RespOf PostDO 转 PostRespVO。
func RespOf(row model.Post) PostRespVO {
	return PostRespVO{
		ID: web.Long(row.ID), Name: row.Name, Code: row.Code, Sort: row.Sort, Status: row.Status,
		Remark: row.Remark, CreateTime: web.Time(row.CreateTime),
	}
}

// PostSimpleRespVO 管理后台 - 岗位信息的精简 Response VO。
type PostSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
}

// SimpleOf PostDO 转 PostSimpleRespVO。
func SimpleOf(row model.Post) PostSimpleRespVO {
	return PostSimpleRespVO{ID: web.Long(row.ID), Name: row.Name}
}

// Handler 管理后台 - 岗位。
type Handler struct {
	service *Service
}

// NewHandler 构造岗位 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。导出 Excel 在 Excel 阶段实现。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/post/create", web.RequirePermission("system:post:create"), h.create)
	routes.Handle(http.MethodPut, "/system/post/update", web.RequirePermission("system:post:update"), h.update)
	routes.Handle(http.MethodDelete, "/system/post/delete", web.RequirePermission("system:post:delete"), h.delete)
	routes.Handle(http.MethodDelete, "/system/post/delete-list", web.RequirePermission("system:post:delete"), h.deleteList)
	routes.Handle(http.MethodGet, "/system/post/get", web.RequirePermission("system:post:query"), h.get)
	routes.Handle(http.MethodGet, "/system/post/list-all-simple", web.Authenticated, h.simpleList)
	routes.Handle(http.MethodGet, "/system/post/simple-list", web.Authenticated, h.simpleList)
	routes.Handle(http.MethodGet, "/system/post/page", web.RequirePermission("system:post:query"), h.page)
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[PostSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreatePost(c.Request.Context(), ts, web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[PostSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdatePost(c.Request.Context(), ts, web.Operator(c), req))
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
	web.RespondTrue(c, h.service.DeletePost(c.Request.Context(), ts, id))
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
	web.RespondTrue(c, h.service.DeletePostList(c.Request.Context(), ts, ids.Values)) // null 成员匹配不到行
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
	row, err := h.service.GetPost(c.Request.Context(), nil, ts, id)
	if err != nil || row == nil {
		web.Respond[*PostRespVO](c, nil, err)
		return
	}
	resp := RespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) simpleList(c *gin.Context) {
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetSimplePostList(c.Request.Context(), ts)
	web.Respond(c, web.MapList(rows, SimpleOf), err)
}

func (h *Handler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &PostPageReqVO{Page: b.Page(true), Code: b.String("code"), Name: b.String("name"), Status: b.Int("status")}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetPostPage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}
