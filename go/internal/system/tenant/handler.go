package tenant

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/model"
)

// Handler 管理后台 - 租户、租户套餐。
type Handler struct {
	service *Service
	dicts   fwdict.DictAPI
}

// NewHandler 构造租户 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts fwdict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。登录前用到的三个接口在 Java 上是 @PermitAll + @TenantIgnore。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/tenant/export-excel", web.RequirePermission("system:tenant:export"), h.exportTenant,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("contactName", "string", false),
		web.QueryParam("contactMobile", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/tenant/get-id-by-name", web.PermitAllTenantIgnore, h.getTenantIDByName, web.QueryParam("name", "string", true), web.Result[web.Long]())
	routes.Handle(http.MethodGet, "/system/tenant/simple-list", web.PermitAllTenantIgnore, h.getTenantSimpleList, web.Result[[]TenantRespVO]())
	routes.Handle(http.MethodGet, "/system/tenant/get-by-website", web.PermitAllTenantIgnore, h.getTenantByWebsite, web.QueryParam("website", "string", true), web.Result[TenantRespVO]())
	routes.Handle(http.MethodPost, "/system/tenant/create", web.RequirePermission("system:tenant:create"), h.createTenant, web.JSONBody[TenantSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/tenant/update", web.RequirePermission("system:tenant:update"), h.updateTenant, web.JSONBody[TenantSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/tenant/delete", web.RequirePermission("system:tenant:delete"), h.deleteTenant, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/tenant/delete-list", web.RequirePermission("system:tenant:delete"), h.deleteTenantList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/tenant/get", web.RequirePermission("system:tenant:query"), h.getTenant, web.QueryParam("id", "integer", true), web.Result[TenantRespVO]())
	routes.Handle(http.MethodGet, "/system/tenant/page", web.RequirePermission("system:tenant:query"), h.tenantPage,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("contactName", "string", false),
		web.QueryParam("contactMobile", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[TenantRespVO]]())

	routes.Handle(http.MethodPost, "/system/tenant-package/create", web.RequirePermission("system:tenant-package:create"), h.createPackage, web.JSONBody[TenantPackageSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/tenant-package/update", web.RequirePermission("system:tenant-package:update"), h.updatePackage, web.JSONBody[TenantPackageSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/tenant-package/delete", web.RequirePermission("system:tenant-package:delete"), h.deletePackage, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/tenant-package/delete-list", web.RequirePermission("system:tenant-package:delete"), h.deletePackageList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/tenant-package/get", web.RequirePermission("system:tenant-package:query"), h.getPackage, web.QueryParam("id", "integer", true), web.Result[TenantPackageRespVO]())
	routes.Handle(http.MethodGet, "/system/tenant-package/page", web.RequirePermission("system:tenant-package:query"), h.packagePage,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("remark", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[TenantPackageRespVO]]())
	routes.Handle(http.MethodGet, "/system/tenant-package/get-simple-list", web.Authenticated, h.simplePackageList, web.Result[[]TenantPackageSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/tenant-package/simple-list", web.Authenticated, h.simplePackageList, web.Result[[]TenantPackageSimpleRespVO]())
}

// getTenantIDByName 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName。
func (h *Handler) getTenantIDByName(c *gin.Context) {
	name, err := web.RequestParam(c, "name")
	if err != nil {
		web.Fail(c, err)
		return
	}
	tenant, err := h.service.GetTenantByName(c.Request.Context(), name)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if tenant == nil {
		web.Success[*web.Long](c, nil)
		return
	}
	id := web.Long(tenant.ID)
	web.Success(c, &id)
}

// getTenantSimpleList 获取开启状态的租户精简列表。Java：TenantController#getTenantSimpleList。
func (h *Handler) getTenantSimpleList(c *gin.Context) {
	tenants, err := h.service.GetTenantListByStatus(c.Request.Context(), enums.StatusEnable)
	if err != nil {
		web.Fail(c, err)
		return
	}
	list := make([]TenantRespVO, 0, len(tenants))
	for _, tenant := range tenants {
		list = append(list, TenantRespVO{ID: web.Long(tenant.ID), Name: tenant.Name})
	}
	web.Success(c, list)
}

// RegisterApp AppTenantController 的域名查询同时标注 @PermitAll 和 @TenantIgnore。
func (h *Handler) RegisterApp(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/tenant/get-by-website", web.PermitAllTenantIgnore, h.getAppTenantByWebsite, web.QueryParam("website", "string", true), web.Result[AppTenantRespVO]())
}

func (h *Handler) getAppTenantByWebsite(c *gin.Context) {
	tenant, err := h.tenantByWebsite(c)
	if err != nil || tenant == nil {
		web.Respond[*AppTenantRespVO](c, nil, err)
		return
	}
	web.Success(c, &AppTenantRespVO{ID: web.Long(tenant.ID), Name: tenant.Name})
}

func (h *Handler) getTenantByWebsite(c *gin.Context) {
	tenant, err := h.tenantByWebsite(c)
	if err != nil || tenant == nil {
		web.Respond[*TenantRespVO](c, nil, err)
		return
	}
	web.Success(c, &TenantRespVO{ID: web.Long(tenant.ID), Name: tenant.Name})
}

// 两端的域名校验、查询和停用判定相同，响应字段由各自的 VO 决定。
func (h *Handler) tenantByWebsite(c *gin.Context) (*model.Tenant, error) {
	website, err := web.RequestParam(c, "website")
	if err != nil {
		return nil, err
	}
	if !web.MatchPattern(websitePattern, website) {
		return nil, exception.InvalidParam("网站域名格式不正确")
	}
	tenant, err := h.service.GetTenantByWebsite(c.Request.Context(), website)
	if err != nil || tenant == nil || tenant.Status == enums.StatusDisable {
		return nil, err
	}
	return tenant, nil
}

// authorized 绑定参数之后判定权限码（租户表忽略租户，不经过 TenantScope）。
func authorized(c *gin.Context, err error) bool {
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return false
	}
	return true
}

func (h *Handler) createTenant(c *gin.Context) {
	req, err := web.Bind[TenantSaveReqVO](c)
	if !authorized(c, err) {
		return
	}
	id, err := h.service.CreateTenant(c.Request.Context(), web.OperateRequest(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateTenant(c *gin.Context) {
	req, err := web.Bind[TenantSaveReqVO](c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.UpdateTenant(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteTenant(c *gin.Context) {
	id, err := web.ID(c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.DeleteTenant(c.Request.Context(), id, web.Operator(c)))
}

func (h *Handler) deleteTenantList(c *gin.Context) {
	ids, err := web.IDs(c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.DeleteTenantList(c.Request.Context(), ids, web.Operator(c)))
}

func (h *Handler) getTenant(c *gin.Context) {
	id, err := web.ID(c)
	if !authorized(c, err) {
		return
	}
	row, err := h.service.GetTenant(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*TenantRespVO](c, nil, err)
		return
	}
	resp := TenantRespOf(*row)
	web.Respond(c, &resp, nil)
}

func bindTenantPage(c *gin.Context) (*TenantPageReqVO, bool) {
	b := web.BindQuery(c)
	req := &TenantPageReqVO{
		Page: b.Page(true), Name: b.String("name"), ContactName: b.String("contactName"),
		ContactMobile: b.String("contactMobile"), Status: b.Int("status"), CreateTime: b.TimeRange("createTime", web.FormatThenSchema),
	}
	return req, authorized(c, b.Err())
}

func (h *Handler) tenantPage(c *gin.Context) {
	req, ok := bindTenantPage(c)
	if !ok {
		return
	}
	resp, err := h.service.GetTenantPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

// exportTenant TenantController#exportTenantExcel：租户.xls，工作表「数据」。
func (h *Handler) exportTenant(c *gin.Context) {
	req, ok := bindTenantPage(c)
	if !ok {
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetTenantPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "租户编号", "租户名", "联系人", "联系手机", "状态", "创建时间")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, dict.TypeCommonStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Name), excel.TextOf(row.ContactName), excel.TextOf(row.ContactMobile),
			status, excel.DateTimeOf(row.CreateTime))
	}
	excel.Write(c, "租户.xls", sheet)
}

func (h *Handler) createPackage(c *gin.Context) {
	req, err := web.Bind[TenantPackageSaveReqVO](c)
	if !authorized(c, err) {
		return
	}
	id, err := h.service.CreateTenantPackage(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updatePackage(c *gin.Context) {
	req, err := web.Bind[TenantPackageSaveReqVO](c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.UpdateTenantPackage(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deletePackage(c *gin.Context) {
	id, err := web.ID(c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.DeleteTenantPackage(c.Request.Context(), id, web.Operator(c)))
}

func (h *Handler) deletePackageList(c *gin.Context) {
	ids, err := web.IDs(c)
	if !authorized(c, err) {
		return
	}
	web.RespondTrue(c, h.service.DeleteTenantPackageList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员按 package_id = NULL 计数为 0、匹配不到行
}

func (h *Handler) getPackage(c *gin.Context) {
	id, err := web.ID(c)
	if !authorized(c, err) {
		return
	}
	row, err := h.service.GetTenantPackage(c.Request.Context(), nil, id)
	if err != nil || row == nil {
		web.Respond[*TenantPackageRespVO](c, nil, err)
		return
	}
	resp := PackageRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) packagePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &TenantPackagePageReqVO{
		Page: b.Page(true), Name: b.String("name"), Status: b.Int("status"), Remark: b.String("remark"),
		CreateTime: b.TimeRange("createTime", web.FormatThenSchema),
	}
	if !authorized(c, b.Err()) {
		return
	}
	resp, err := h.service.GetTenantPackagePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) simplePackageList(c *gin.Context) {
	rows, err := h.service.GetTenantPackageListByStatus(c.Request.Context(), enums.StatusEnable)
	web.Respond(c, web.MapList(rows, func(row model.TenantPackage) TenantPackageSimpleRespVO {
		return TenantPackageSimpleRespVO{ID: web.Long(row.ID), Name: row.Name}
	}), err)
}
