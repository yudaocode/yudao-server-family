package post

import (
	"net/http"

	"github.com/gin-gonic/gin"

	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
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
	dicts   fwdict.DictAPI
}

// NewHandler 构造岗位 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts fwdict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/post/export-excel", web.RequirePermission("system:post:export"), h.export,
		web.PageParams(),
		web.QueryParam("code", "string", false),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		excel.Download())
	routes.Handle(http.MethodPost, "/system/post/create", web.RequirePermission("system:post:create"), h.create, web.JSONBody[PostSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/post/update", web.RequirePermission("system:post:update"), h.update, web.JSONBody[PostSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/post/delete", web.RequirePermission("system:post:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/post/delete-list", web.RequirePermission("system:post:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/post/get", web.RequirePermission("system:post:query"), h.get, web.QueryParam("id", "integer", true), web.Result[PostRespVO]())
	routes.Handle(http.MethodGet, "/system/post/list-all-simple", web.Authenticated, h.simpleList, web.Result[[]PostSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/post/simple-list", web.Authenticated, h.simpleList, web.Result[[]PostSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/post/page", web.RequirePermission("system:post:query"), h.page,
		web.PageParams(),
		web.QueryParam("code", "string", false),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[PostRespVO]]())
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
	web.RespondTrue(c, h.service.DeletePost(c.Request.Context(), web.Operator(c), ts, id))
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
	web.RespondTrue(c, h.service.DeletePostList(c.Request.Context(), web.Operator(c), ts, ids.Values)) // null 成员匹配不到行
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

// bindPage 绑定并校验 PostPageReqVO，再判定权限、取租户（分页与导出共用）。
func bindPage(c *gin.Context) (*PostPageReqVO, tenant.Scope, error) {
	b := web.BindQuery(c)
	req := &PostPageReqVO{Page: b.Page(true), Code: b.String("code"), Name: b.String("name"), Status: b.Int("status")}
	if err := b.Err(); err != nil {
		return nil, tenant.Scope{}, err
	}
	ts, err := web.TenantScope(c)
	return req, ts, err
}

func (h *Handler) page(c *gin.Context) {
	req, ts, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetPostPage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}

// export PostController#export：岗位数据.xls，工作表「岗位列表」。
func (h *Handler) export(c *gin.Context) {
	req, ts, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetPostPage(c.Request.Context(), ts, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("岗位列表", "岗位序号", "岗位名称", "岗位编码", "岗位排序", "状态")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, dict.TypeCommonStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Name), excel.Text(row.Code), excel.Int(row.Sort), status)
	}
	excel.Write(c, "岗位数据.xls", sheet)
}
