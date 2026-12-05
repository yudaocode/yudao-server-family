package config

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// ConfigSaveReqVO 管理后台 - 参数配置创建/修改 Request VO。
type ConfigSaveReqVO struct {
	ID       *int64  `json:"id"`
	Category *string `json:"category" validate:"notempty,length=0-50" msg:"notempty=参数分组不能为空;length=参数名称不能超过 50 个字符"`
	Name     *string `json:"name" validate:"notblank,length=0-100" msg:"notblank=参数名称不能为空;length=参数名称不能超过 100 个字符"`
	Key      *string `json:"key" validate:"notblank,length=0-100" msg:"notblank=参数键名长度不能为空;length=参数键名长度不能超过 100 个字符"`
	Value    *string `json:"value" validate:"notblank,length=0-500" msg:"notblank=参数键值不能为空;length=参数键值长度不能超过 500 个字符"`
	Visible  *bool   `json:"visible" validate:"required" msg:"required=是否可见不能为空"`
	Remark   *string `json:"remark"`
}

// ConfigPageReqVO 管理后台 - 参数配置分页 Request VO（@Valid）。
type ConfigPageReqVO struct {
	Page       web.PageParam
	Name       *string
	Key        *string
	Type       *int32
	CreateTime web.TimeRange
}

// ConfigRespVO 管理后台 - 参数配置信息 Response VO。
type ConfigRespVO struct {
	ID         web.Long `json:"id"`
	Category   string   `json:"category"`
	Name       string   `json:"name"`
	Key        string   `json:"key"`
	Value      string   `json:"value"`
	Type       int      `json:"type"`
	Visible    bool     `json:"visible"`
	Remark     *string  `json:"remark"`
	CreateTime web.Time `json:"createTime"`
}

// RespOf ConfigDO 转 ConfigRespVO（ConfigConvert：configKey 对应 key）。
func RespOf(row model.Config) ConfigRespVO {
	return ConfigRespVO{
		ID: web.Long(row.ID), Category: row.Category, Name: row.Name, Key: row.ConfigKey, Value: row.Value,
		Type: row.Type, Visible: bool(row.Visible), Remark: row.Remark, CreateTime: web.Time(row.CreateTime),
	}
}

// Handler 管理后台 - 参数配置。
type Handler struct {
	service *Service
}

// NewHandler 构造参数配置 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。导出 Excel 在 Excel 阶段实现。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/infra/config/create", web.RequirePermission("infra:config:create"), h.create)
	routes.Handle(http.MethodPut, "/infra/config/update", web.RequirePermission("infra:config:update"), h.update)
	routes.Handle(http.MethodDelete, "/infra/config/delete", web.RequirePermission("infra:config:delete"), h.delete)
	routes.Handle(http.MethodDelete, "/infra/config/delete-list", web.RequirePermission("infra:config:delete"), h.deleteList)
	routes.Handle(http.MethodGet, "/infra/config/get", web.RequirePermission("infra:config:query"), h.get)
	routes.Handle(http.MethodGet, "/infra/config/get-value-by-key", web.Authenticated, h.getValueByKey)
	routes.Handle(http.MethodGet, "/infra/config/page", web.RequirePermission("infra:config:query"), h.page)
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[ConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateConfig(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[ConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateConfig(c.Request.Context(), web.Operator(c), req))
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
	web.RespondTrue(c, h.service.DeleteConfig(c.Request.Context(), id))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && ids.Empty() {
		err = web.ErrSelectByIDsEmpty // ConfigServiceImpl#deleteConfigList 先 selectByIds
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteConfigList(c.Request.Context(), ids.Values)) // null 成员匹配不到行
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
	row, err := h.service.GetConfig(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*ConfigRespVO](c, nil, err)
		return
	}
	resp := RespOf(*row)
	web.Respond(c, &resp, nil)
}

// getValueByKey ConfigController#getConfigKey：不存在返回 null，不可见的配置不返回给前端。
func (h *Handler) getValueByKey(c *gin.Context) {
	key, err := web.ParamsOf(c).RequiredString("key")
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetConfigByKey(c.Request.Context(), key)
	if err != nil || row == nil {
		web.Respond[*string](c, nil, err)
		return
	}
	if !bool(row.Visible) {
		web.Fail(c, exception.New(enums.ConfigGetValueErrorIfVisible))
		return
	}
	web.Respond(c, &row.Value, nil)
}

func (h *Handler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &ConfigPageReqVO{
		Page: b.Page(true), Name: b.String("name"), Key: b.String("key"), Type: b.Int("type"),
		CreateTime: b.TimeRange("createTime"),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetConfigPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}
