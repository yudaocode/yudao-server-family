package config

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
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
	dicts   dict.DictAPI
}

// NewHandler 构造参数配置 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts dict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/config/export-excel", web.RequirePermission("infra:config:export"), h.export,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("key", "string", false),
		web.QueryParam("type", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodPost, "/infra/config/create", web.RequirePermission("infra:config:create"), h.create, web.JSONBody[ConfigSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/infra/config/update", web.RequirePermission("infra:config:update"), h.update, web.JSONBody[ConfigSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/config/delete", web.RequirePermission("infra:config:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/config/delete-list", web.RequirePermission("infra:config:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/config/get", web.RequirePermission("infra:config:query"), h.get, web.QueryParam("id", "integer", true), web.Result[ConfigRespVO]())
	routes.Handle(http.MethodGet, "/infra/config/get-value-by-key", web.Authenticated, h.getValueByKey, web.QueryParam("key", "string", true), web.Result[string]())
	routes.Handle(http.MethodGet, "/infra/config/page", web.RequirePermission("infra:config:query"), h.page,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("key", "string", false),
		web.QueryParam("type", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[ConfigRespVO]]())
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
	web.RespondTrue(c, h.service.DeleteConfig(c.Request.Context(), id, web.Operator(c)))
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
	web.RespondTrue(c, h.service.DeleteConfigList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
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

// bindPage 绑定 ConfigPageReqVO（validate 对应接口参数上有没有 @Valid），再做权限校验。
func bindPage(c *gin.Context, validate bool) (*ConfigPageReqVO, error) {
	b := web.BindQuery(c)
	req := &ConfigPageReqVO{
		Page: b.Page(validate), Name: b.String("name"), Key: b.String("key"), Type: b.Int("type"),
		CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) page(c *gin.Context) {
	req, err := bindPage(c, true)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetConfigPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

// export ConfigController#exportConfig（参数没有 @Valid）：参数配置.xls，工作表「数据」。
func (h *Handler) export(c *gin.Context) {
	req, err := bindPage(c, false)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetConfigPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := dict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "参数配置序号", "参数分类", "参数名称", "参数键名", "参数键值", "参数类型", "是否可见", "备注", "创建时间")
	for _, row := range page.List {
		configType, err := excel.DictCell(dicts, enums.DictTypeConfigType, row.Type)
		if err != nil {
			web.Fail(c, err)
			return
		}
		visible, err := excel.DictCell(dicts, enums.DictTypeBooleanString, row.Visible)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Category), excel.Text(row.Name), excel.Text(row.Key),
			excel.Text(row.Value), configType, visible, excel.TextOf(row.Remark), excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "参数配置.xls", sheet)
}
