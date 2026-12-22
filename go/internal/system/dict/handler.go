package dict

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// DictTypeSaveReqVO 管理后台 - 字典类型创建/修改 Request VO。
type DictTypeSaveReqVO struct {
	ID     *int64  `json:"id"`
	Name   *string `json:"name" validate:"notblank,length=0-100" msg:"notblank=字典名称不能为空;length=字典类型名称长度不能超过100个字符"`
	Type   *string `json:"type" validate:"required,length=0-100" msg:"required=字典类型不能为空;length=字典类型类型长度不能超过 100 个字符"`
	Status *int32  `json:"status" validate:"required" msg:"required=状态不能为空"`
	Remark *string `json:"remark"`
}

// DictTypePageReqVO 管理后台 - 字典类型分页列表 Request VO（@Valid）。
type DictTypePageReqVO struct {
	Page       web.PageParam
	Name       *string
	Type       *string
	Status     *int32
	CreateTime web.TimeRange
}

// DictTypeRespVO 管理后台 - 字典类型信息 Response VO。
type DictTypeRespVO struct {
	ID         web.Long `json:"id"`
	Name       string   `json:"name"`
	Type       string   `json:"type"`
	Status     int      `json:"status"`
	Remark     *string  `json:"remark"`
	CreateTime web.Time `json:"createTime"`
}

func typeRespOf(row model.DictType) DictTypeRespVO {
	return DictTypeRespVO{
		ID: web.Long(row.ID), Name: row.Name, Type: row.Type, Status: row.Status, Remark: row.Remark,
		CreateTime: web.Time(row.CreateTime),
	}
}

// DictTypeSimpleRespVO 管理后台 - 字典类型精简信息 Response VO。
type DictTypeSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
	Type string   `json:"type"`
}

// DictDataSaveReqVO 管理后台 - 字典数据创建/修改 Request VO。
type DictDataSaveReqVO struct {
	ID        *int64  `json:"id"`
	Sort      *int32  `json:"sort" validate:"required" msg:"required=显示顺序不能为空"`
	Label     *string `json:"label" validate:"notblank,length=0-100" msg:"notblank=字典标签不能为空;length=字典标签长度不能超过100个字符"`
	Value     *string `json:"value" validate:"notblank,length=0-100" msg:"notblank=字典键值不能为空;length=字典键值长度不能超过100个字符"`
	DictType  *string `json:"dictType" validate:"notblank,length=0-100" msg:"notblank=字典类型不能为空;length=字典类型长度不能超过100个字符"`
	Status    *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=修改状态必须是 [0, 1]"`
	ColorType *string `json:"colorType"`
	CSSClass  *string `json:"cssClass"`
	Remark    *string `json:"remark"`
}

// DictDataPageReqVO 管理后台 - 字典类型分页列表 Request VO（@Valid）。
type DictDataPageReqVO struct {
	Page     web.PageParam
	Label    *string
	DictType *string
	Status   *int32
}

// DictDataRespVO 管理后台 - 字典数据信息 Response VO。
type DictDataRespVO struct {
	ID         web.Long `json:"id"`
	Sort       int      `json:"sort"`
	Label      string   `json:"label"`
	Value      string   `json:"value"`
	DictType   string   `json:"dictType"`
	Status     int      `json:"status"`
	ColorType  *string  `json:"colorType"`
	CSSClass   *string  `json:"cssClass"`
	Remark     *string  `json:"remark"`
	CreateTime web.Time `json:"createTime"`
}

func dataRespOf(row model.DictData) DictDataRespVO {
	return DictDataRespVO{
		ID: web.Long(row.ID), Sort: row.Sort, Label: row.Label, Value: row.Value, DictType: row.DictType,
		Status: row.Status, ColorType: row.ColorType, CSSClass: row.CSSClass, Remark: row.Remark,
		CreateTime: web.Time(row.CreateTime),
	}
}

// DictDataSimpleRespVO 管理后台 - 数据字典精简 Response VO。
type DictDataSimpleRespVO struct {
	DictType  string  `json:"dictType"`
	Value     string  `json:"value"`
	Label     string  `json:"label"`
	ColorType *string `json:"colorType"`
	CSSClass  *string `json:"cssClass"`
}

// AppDictDataRespVO 用户 App - 字典数据信息。
type AppDictDataRespVO struct {
	ID       web.Long `json:"id"`
	Label    string   `json:"label"`
	Value    string   `json:"value"`
	DictType string   `json:"dictType"`
}

// Handler 字典类型、字典数据。
type Handler struct {
	service *Service
}

// NewHandler 构造字典 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	// 字典类型的导出只要求 system:dict:query（DictTypeController#export）
	routes.Handle(http.MethodGet, "/system/dict-type/export-excel", web.RequirePermission("system:dict:query"), h.exportType,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("type", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/dict-data/export-excel", web.RequirePermission("system:dict:export"), h.exportData,
		web.PageParams(),
		web.QueryParam("label", "string", false),
		web.QueryParam("dictType", "string", false),
		web.QueryParam("status", "integer", false),
		excel.Download())
	routes.Handle(http.MethodPost, "/system/dict-type/create", web.RequirePermission("system:dict:create"), h.createType, web.JSONBody[DictTypeSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/dict-type/update", web.RequirePermission("system:dict:update"), h.updateType, web.JSONBody[DictTypeSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dict-type/delete", web.RequirePermission("system:dict:delete"), h.deleteType, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dict-type/delete-list", web.RequirePermission("system:dict:delete"), h.deleteTypeList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/dict-type/page", web.RequirePermission("system:dict:query"), h.typePage,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("type", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[DictTypeRespVO]]())
	routes.Handle(http.MethodGet, "/system/dict-type/get", web.RequirePermission("system:dict:query"), h.getType, web.QueryParam("id", "integer", true), web.Result[DictTypeRespVO]())
	routes.Handle(http.MethodGet, "/system/dict-type/list-all-simple", web.Authenticated, h.simpleTypeList, web.Result[[]DictTypeSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/dict-type/simple-list", web.Authenticated, h.simpleTypeList, web.Result[[]DictTypeSimpleRespVO]())

	routes.Handle(http.MethodPost, "/system/dict-data/create", web.RequirePermission("system:dict:create"), h.createData, web.JSONBody[DictDataSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/dict-data/update", web.RequirePermission("system:dict:update"), h.updateData, web.JSONBody[DictDataSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dict-data/delete", web.RequirePermission("system:dict:delete"), h.deleteData, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/dict-data/delete-list", web.RequirePermission("system:dict:delete"), h.deleteDataList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/dict-data/list-all-simple", web.Authenticated, h.simpleDataList, web.Result[[]DictDataSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/dict-data/simple-list", web.Authenticated, h.simpleDataList, web.Result[[]DictDataSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/dict-data/page", web.RequirePermission("system:dict:query"), h.dataPage,
		web.PageParams(),
		web.QueryParam("label", "string", false),
		web.QueryParam("dictType", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[DictDataRespVO]]())
	routes.Handle(http.MethodGet, "/system/dict-data/get", web.RequirePermission("system:dict:query"), h.getData, web.QueryParam("id", "integer", true), web.Result[DictDataRespVO]())
}

func (h *Handler) createType(c *gin.Context) {
	req, err := web.Bind[DictTypeSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateDictType(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateType(c *gin.Context) {
	req, err := web.Bind[DictTypeSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateDictType(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteType(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDictType(c.Request.Context(), id))
}

func (h *Handler) deleteTypeList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && ids.Empty() {
		err = web.ErrSelectByIDsEmpty // DictTypeServiceImpl#deleteDictTypeList 先 selectByIds
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDictTypeList(c.Request.Context(), ids.Values)) // null 成员按 id = NULL 匹配不到行
}

// bindTypePage 绑定并校验 DictTypePageReqVO，再判定权限（分页与导出共用）。
func bindTypePage(c *gin.Context) (*DictTypePageReqVO, error) {
	b := web.BindQuery(c)
	req := &DictTypePageReqVO{
		Page: b.Page(true), Name: b.String("name"), Type: b.String("type"), Status: b.Int("status"),
		CreateTime: b.TimeRange("createTime", web.FormatThenSchema),
	}
	b.Validate(func() error { return maxLength(req.Type, 100, "字典类型类型长度不能超过100个字符") })
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) typePage(c *gin.Context) {
	req, err := bindTypePage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetDictTypePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) getType(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetDictType(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*DictTypeRespVO](c, nil, err)
		return
	}
	resp := typeRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) simpleTypeList(c *gin.Context) {
	rows, err := h.service.GetDictTypeList(c.Request.Context())
	web.Respond(c, web.MapList(rows, func(row model.DictType) DictTypeSimpleRespVO {
		return DictTypeSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, Type: row.Type}
	}), err)
}

func (h *Handler) createData(c *gin.Context) {
	req, err := web.Bind[DictDataSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateDictData(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateData(c *gin.Context) {
	req, err := web.Bind[DictDataSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateDictData(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteData(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDictData(c.Request.Context(), id, web.Operator(c)))
}

func (h *Handler) deleteDataList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteDictDataList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
}

// RegisterApp AppDictDataController 免登录，仍需通过租户校验。
func (h *Handler) RegisterApp(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/dict-data/type", web.PermitAll, h.getDictDataListByType, web.QueryParam("type", "string", true), web.Result[[]AppDictDataRespVO]())
}

func (h *Handler) getDictDataListByType(c *gin.Context) {
	dictType, err := web.RequestParam(c, "type")
	if err != nil {
		web.Fail(c, err)
		return
	}
	status := enums.StatusEnable
	rows, err := h.service.GetDictDataList(c.Request.Context(), &status, &dictType)
	web.Respond(c, web.MapList(rows, func(row model.DictData) AppDictDataRespVO {
		return AppDictDataRespVO{ID: web.Long(row.ID), Label: row.Label, Value: row.Value, DictType: row.DictType}
	}), err)
}

func (h *Handler) simpleDataList(c *gin.Context) {
	status := enums.StatusEnable
	rows, err := h.service.GetDictDataList(c.Request.Context(), &status, nil)
	web.Respond(c, web.MapList(rows, func(row model.DictData) DictDataSimpleRespVO {
		return DictDataSimpleRespVO{DictType: row.DictType, Value: row.Value, Label: row.Label, ColorType: row.ColorType, CSSClass: row.CSSClass}
	}), err)
}

// bindDataPage 绑定并校验 DictDataPageReqVO，再判定权限（分页与导出共用）。
func bindDataPage(c *gin.Context) (*DictDataPageReqVO, error) {
	b := web.BindQuery(c)
	req := &DictDataPageReqVO{Page: b.Page(true), Label: b.String("label"), DictType: b.String("dictType"), Status: b.Int("status")}
	b.Validate(func() error { return maxLength(req.Label, 100, "字典标签长度不能超过100个字符") })
	b.Validate(func() error { return maxLength(req.DictType, 100, "字典类型类型长度不能超过100个字符") })
	b.Validate(func() error {
		if req.Status != nil && *req.Status != enums.StatusEnable && *req.Status != enums.StatusDisable {
			return web.InvalidParam("修改状态必须是 [0, 1]")
		}
		return nil
	})
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) dataPage(c *gin.Context) {
	req, err := bindDataPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetDictDataPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) getData(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetDictData(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*DictDataRespVO](c, nil, err)
		return
	}
	resp := dataRespOf(*row)
	web.Respond(c, &resp, nil)
}

// maxLength @Size(max)：null 通过，按 UTF-16 长度比较。
func maxLength(value *string, limit int, message string) error {
	if value != nil && web.UTF16Length(*value) > limit {
		return web.InvalidParam(message)
	}
	return nil
}
