package datasource

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
)

// DataSourceConfigSaveReqVO 管理后台 - 数据源配置创建/修改 Request VO：各字段只要求非 null。
type DataSourceConfigSaveReqVO struct {
	ID       *int64  `json:"id"`
	Name     *string `json:"name" validate:"required" msg:"required=数据源名称不能为空"`
	URL      *string `json:"url" validate:"required" msg:"required=数据源连接不能为空"`
	Username *string `json:"username" validate:"required" msg:"required=用户名不能为空"`
	Password *string `json:"password" validate:"required" msg:"required=密码不能为空"`
}

// DataSourceConfigRespVO 管理后台 - 数据源配置 Response VO（不含密码）。主库的 createTime 为 null。
type DataSourceConfigRespVO struct {
	ID         web.Long  `json:"id"`
	Name       string    `json:"name"`
	URL        string    `json:"url"`
	Username   string    `json:"username"`
	CreateTime *web.Time `json:"createTime"`
}

func respOf(config *DataSourceConfig) DataSourceConfigRespVO {
	resp := DataSourceConfigRespVO{ID: web.Long(config.ID), Name: config.Name, URL: config.URL, Username: config.Username}
	if config.Row != nil {
		createTime := web.Time(config.Row.CreateTime)
		resp.CreateTime = &createTime
	}
	return resp
}

// Handler 管理后台 - 数据源配置。
type Handler struct {
	service *Service
}

// NewHandler 构造数据源配置 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/infra/data-source-config/create", web.RequirePermission("infra:data-source-config:create"), h.create, web.JSONBody[DataSourceConfigSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/infra/data-source-config/update", web.RequirePermission("infra:data-source-config:update"), h.update, web.JSONBody[DataSourceConfigSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/data-source-config/delete", web.RequirePermission("infra:data-source-config:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/data-source-config/delete-list", web.RequirePermission("infra:data-source-config:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/data-source-config/get", web.RequirePermission("infra:data-source-config:query"), h.get, web.QueryParam("id", "integer", true), web.Result[DataSourceConfigRespVO]())
	routes.Handle(http.MethodGet, "/infra/data-source-config/list", web.RequirePermission("infra:data-source-config:query"), h.list, web.Result[[]DataSourceConfigRespVO]())
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[DataSourceConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateDataSourceConfig(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[DataSourceConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateDataSourceConfig(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDataSourceConfig(c.Request.Context(), web.Operator(c), id))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDataSourceConfigList(c.Request.Context(), web.Operator(c), ids.Values))
}

func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	config, err := h.service.GetDataSourceConfig(c.Request.Context(), id)
	if err != nil || config == nil {
		web.Respond[*DataSourceConfigRespVO](c, nil, err)
		return
	}
	resp := respOf(config)
	web.Respond(c, &resp, nil)
}

func (h *Handler) list(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	configs, err := h.service.GetDataSourceConfigList(c.Request.Context())
	resp := make([]DataSourceConfigRespVO, 0, len(configs))
	for _, config := range configs {
		resp = append(resp, respOf(config))
	}
	web.Respond(c, resp, err)
}
