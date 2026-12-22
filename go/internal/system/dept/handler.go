package dept

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/web"
)

// Handler 管理后台 - 部门。
type Handler struct {
	service *Service
}

// NewHandler 构造部门 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/dept/create", web.RequirePermission("system:dept:create"), h.create, web.JSONBody[DeptSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/dept/update", web.RequirePermission("system:dept:update"), h.update, web.JSONBody[DeptSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dept/delete", web.RequirePermission("system:dept:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dept/delete-list", web.RequirePermission("system:dept:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/dept/list", web.RequirePermission("system:dept:query"), h.list,
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[[]DeptRespVO]())
	routes.Handle(http.MethodGet, "/system/dept/list-all-simple", web.Authenticated, h.simpleList, web.Result[[]DeptSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/dept/simple-list", web.Authenticated, h.simpleList, web.Result[[]DeptSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/dept/get", web.RequirePermission("system:dept:query"), h.get, web.QueryParam("id", "integer", true), web.Result[DeptRespVO]())
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[DeptSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateDept(c.Request.Context(), ts, ds, web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[DeptSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateDept(c.Request.Context(), ts, ds, web.Operator(c), req))
}

func (h *Handler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDept(c.Request.Context(), web.Operator(c), ts, ds, id))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDeptList(c.Request.Context(), web.Operator(c), ts, ds, ids))
}

// list DeptListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。
func (h *Handler) list(c *gin.Context) {
	params := web.ParamsOf(c)
	name := params.PropString("name")
	status, err := params.PropInt("status")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetDeptList(c.Request.Context(), ts, ds, name, status)
	web.Respond(c, web.MapList(rows, RespOf), err)
}

func (h *Handler) simpleList(c *gin.Context) {
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	status := int32(enums.StatusEnable)
	rows, err := h.service.GetDeptList(c.Request.Context(), ts, ds, nil, &status)
	web.Respond(c, web.MapList(rows, SimpleOf), err)
}

func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetDept(c.Request.Context(), ts, ds, id)
	if err != nil || row == nil {
		web.Respond[*DeptRespVO](c, nil, err)
		return
	}
	resp := RespOf(*row)
	web.Respond(c, &resp, nil)
}
