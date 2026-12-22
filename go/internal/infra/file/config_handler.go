package file

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/model"
)

// FileConfigSaveReqVO 管理后台 - 文件配置创建/修改 Request VO。
type FileConfigSaveReqVO struct {
	ID      *int64         `json:"id"`
	Name    *string        `json:"name" validate:"required" msg:"required=配置名不能为空"`
	Storage *int32         `json:"storage" validate:"required" msg:"required=存储器不能为空"`
	Config  map[string]any `json:"config" validate:"required" msg:"required=存储配置不能为空"`
	Remark  *string        `json:"remark"`
}

// FileConfigPageReqVO 管理后台 - 文件配置分页 Request VO（@Valid）。
type FileConfigPageReqVO struct {
	Page       web.PageParam
	Name       *string
	Storage    *int32
	CreateTime web.TimeRange
}

// FileConfigRespVO 管理后台 - 文件配置 Response VO。
type FileConfigRespVO struct {
	ID      web.Long `json:"id"`
	Name    string   `json:"name"`
	Storage int      `json:"storage"`
	Master  bool     `json:"master"`
	// Config 库里为空白文本时为 null（AbstractJsonTypeHandler）
	Config     *ClientConfig `json:"config"`
	Remark     *string       `json:"remark"`
	CreateTime web.Time      `json:"createTime"`
}

func configRespOf(row model.FileConfig) (FileConfigRespVO, error) {
	config, err := readStoredConfig(row.Config)
	if err != nil {
		return FileConfigRespVO{}, err
	}
	return FileConfigRespVO{
		ID: web.Long(row.ID), Name: row.Name, Storage: row.Storage, Master: bool(row.Master), Config: config,
		Remark: row.Remark, CreateTime: web.Time(row.CreateTime),
	}, nil
}

// ConfigHandler 管理后台 - 文件配置。
type ConfigHandler struct {
	service *ConfigService
}

// NewConfigHandler 构造文件配置 handler。
func NewConfigHandler(service *ConfigService) *ConfigHandler {
	return &ConfigHandler{service: service}
}

// Register 登记路由。
func (h *ConfigHandler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/infra/file-config/create", web.RequirePermission("infra:file-config:create"), h.create, web.JSONBody[FileConfigSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/infra/file-config/update", web.RequirePermission("infra:file-config:update"), h.update, web.JSONBody[FileConfigSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPut, "/infra/file-config/update-master", web.RequirePermission("infra:file-config:update"), h.updateMaster, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/file-config/delete", web.RequirePermission("infra:file-config:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/file-config/delete-list", web.RequirePermission("infra:file-config:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/file-config/get", web.RequirePermission("infra:file-config:query"), h.get, web.QueryParam("id", "integer", true), web.Result[FileConfigRespVO]())
	routes.Handle(http.MethodGet, "/infra/file-config/page", web.RequirePermission("infra:file-config:query"), h.page,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("storage", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[FileConfigRespVO]]())
	routes.Handle(http.MethodGet, "/infra/file-config/test", web.RequirePermission("infra:file-config:query"), h.test, web.QueryParam("id", "integer", true), web.Result[string]())
}

func (h *ConfigHandler) create(c *gin.Context) {
	req, err := web.Bind[FileConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateFileConfig(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *ConfigHandler) update(c *gin.Context) {
	req, err := web.Bind[FileConfigSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateFileConfig(c.Request.Context(), web.Operator(c), req))
}

func (h *ConfigHandler) updateMaster(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateFileConfigMaster(c.Request.Context(), web.Operator(c), id))
}

func (h *ConfigHandler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteFileConfig(c.Request.Context(), id, web.Operator(c)))
}

func (h *ConfigHandler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && ids.Empty() {
		err = web.ErrSelectByIDsEmpty // FileConfigServiceImpl#deleteFileConfigList 先 selectByIds
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteFileConfigList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
}

func (h *ConfigHandler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetFileConfig(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*FileConfigRespVO](c, nil, err)
		return
	}
	resp, err := configRespOf(*row)
	web.Respond(c, &resp, err)
}

func (h *ConfigHandler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &FileConfigPageReqVO{
		Page: b.Page(true), Name: b.String("name"), Storage: b.Int("storage"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetFileConfigPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *ConfigHandler) test(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	url, err := h.service.TestFileConfig(c.Request.Context(), web.Operator(c), id)
	web.Respond(c, url, err)
}
