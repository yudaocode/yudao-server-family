package permission

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/model"
)

// Handler 管理后台 - 角色、菜单、权限。
type Handler struct {
	service *Service
	dicts   fwdict.DictAPI
}

// NewHandler 构造角色、菜单、权限 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts fwdict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/role/export-excel", web.RequirePermission("system:role:export"), h.exportRole,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("code", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodPost, "/system/role/create", web.RequirePermission("system:role:create"), h.createRole, web.JSONBody[RoleSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/role/update", web.RequirePermission("system:role:update"), h.updateRole, web.JSONBody[RoleSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/role/delete", web.RequirePermission("system:role:delete"), h.deleteRole, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/role/delete-list", web.RequirePermission("system:role:delete"), h.deleteRoleList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/role/get", web.RequirePermission("system:role:query"), h.getRole, web.QueryParam("id", "integer", true), web.Result[RoleRespVO]())
	routes.Handle(http.MethodGet, "/system/role/page", web.RequirePermission("system:role:query"), h.rolePage,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("code", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[RoleRespVO]]())
	routes.Handle(http.MethodGet, "/system/role/list-all-simple", web.Authenticated, h.simpleRoleList, web.Result[[]RoleRespVO]())
	routes.Handle(http.MethodGet, "/system/role/simple-list", web.Authenticated, h.simpleRoleList, web.Result[[]RoleRespVO]())

	routes.Handle(http.MethodPost, "/system/menu/create", web.RequirePermission("system:menu:create"), h.createMenu, web.JSONBody[MenuSaveVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/menu/update", web.RequirePermission("system:menu:update"), h.updateMenu, web.JSONBody[MenuSaveVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/menu/delete", web.RequirePermission("system:menu:delete"), h.deleteMenu, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/menu/delete-list", web.RequirePermission("system:menu:delete"), h.deleteMenuList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/menu/list", web.RequirePermission("system:menu:query"), h.menuList,
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[[]MenuRespVO]())
	routes.Handle(http.MethodGet, "/system/menu/list-all-simple", web.Authenticated, h.simpleMenuList, web.Result[[]MenuSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/menu/simple-list", web.Authenticated, h.simpleMenuList, web.Result[[]MenuSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/menu/get", web.RequirePermission("system:menu:query"), h.getMenu, web.QueryParam("id", "integer", true), web.Result[MenuRespVO]())

	routes.Handle(http.MethodGet, "/system/permission/list-role-menus", web.RequirePermission("system:permission:assign-role-menu"), h.listRoleMenus, web.QueryParam("roleId", "integer", true), web.Result[[]web.Long]())
	routes.Handle(http.MethodPost, "/system/permission/assign-role-menu", web.RequirePermission("system:permission:assign-role-menu"), h.assignRoleMenu, web.JSONBody[PermissionAssignRoleMenuReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/permission/assign-role-data-scope", web.RequirePermission("system:permission:assign-role-data-scope"), h.assignRoleDataScope, web.JSONBody[PermissionAssignRoleDataScopeReqVO](), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/permission/list-user-roles", web.RequirePermission("system:permission:assign-user-role"), h.listUserRoles, web.QueryParam("userId", "integer", true), web.Result[[]web.Long]())
	routes.Handle(http.MethodPost, "/system/permission/assign-user-role", web.RequirePermission("system:permission:assign-user-role"), h.assignUserRole, web.JSONBody[PermissionAssignUserRoleReqVO](), web.Result[bool]())
}

// ---------- 角色 ----------

func (h *Handler) createRole(c *gin.Context) {
	req, err := web.Bind[RoleSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateAdminRole(c.Request.Context(), web.OperateRequest(c), ts, req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateRole(c *gin.Context) {
	req, err := web.Bind[RoleSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateRole(c.Request.Context(), web.OperateRequest(c), ts, req))
}

func (h *Handler) deleteRole(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteRole(c.Request.Context(), web.OperateRequest(c), ts, id))
}

func (h *Handler) deleteRoleList(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteRoleList(c.Request.Context(), web.Operator(c), ts, ids))
}

func (h *Handler) getRole(c *gin.Context) {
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
	row, err := h.service.GetRole(c.Request.Context(), nil, ts, id)
	if err != nil || row == nil {
		web.Respond[*RoleRespVO](c, nil, err)
		return
	}
	resp := RoleRespOf(*row)
	web.Respond(c, &resp, nil)
}

// bindRolePage 绑定 RolePageReqVO，再判定权限、取租户。分页接口没有 @Valid（validate 为 false），导出有 @Validated。
func bindRolePage(c *gin.Context, validate bool) (*RolePageReqVO, tenant.Scope, error) {
	b := web.BindQuery(c)
	req := &RolePageReqVO{
		Page: b.Page(validate), Name: b.String("name"), Code: b.String("code"), Status: b.Int("status"),
		CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	if err := b.Err(); err != nil {
		return nil, tenant.Scope{}, err
	}
	ts, err := web.TenantScope(c)
	return req, ts, err
}

func (h *Handler) rolePage(c *gin.Context) {
	req, ts, err := bindRolePage(c, false)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetRolePage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}

// exportRole RoleController#export：角色数据.xls，工作表「数据」。
func (h *Handler) exportRole(c *gin.Context) {
	req, ts, err := bindRolePage(c, true)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetRolePage(c.Request.Context(), ts, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "角色序号", "角色名称", "角色标志", "角色排序", "角色状态", "数据范围")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, dict.TypeCommonStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		dataScope, err := excel.DictCell(dicts, dict.TypeDataScope, row.DataScope)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Name), excel.Text(row.Code), excel.Int(row.Sort), status, dataScope)
	}
	excel.Write(c, "角色数据.xls", sheet)
}

func (h *Handler) simpleRoleList(c *gin.Context) {
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetSimpleRoleList(c.Request.Context(), ts)
	web.Respond(c, web.MapList(rows, RoleRespOf), err)
}

// ---------- 菜单 ----------

func (h *Handler) createMenu(c *gin.Context) {
	req, err := web.Bind[MenuSaveVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateMenu(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateMenu(c *gin.Context) {
	req, err := web.Bind[MenuSaveVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateMenu(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) deleteMenu(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteMenu(c.Request.Context(), web.Operator(c), ts, id))
}

func (h *Handler) deleteMenuList(c *gin.Context) {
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
	web.RespondTrue(c, h.service.DeleteMenuList(c.Request.Context(), web.Operator(c), ts, ids))
}

func (h *Handler) menusByTenant(c *gin.Context, name *string, status *int) ([]model.Menu, error) {
	ts, err := web.TenantScope(c)
	if err != nil {
		return nil, err
	}
	user := web.LoginUser(c)
	return h.service.GetMenuListByTenant(c.Request.Context(), ts, user.ID, user.TenantID, name, status)
}

// menuList MenuListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。
func (h *Handler) menuList(c *gin.Context) {
	b := web.BindQuery(c)
	name, status := b.String("name"), b.Int("status")
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	var statusValue *int
	if status != nil {
		value := int(*status)
		statusValue = &value
	}
	rows, err := h.menusByTenant(c, name, statusValue)
	web.Respond(c, web.MapList(rows, MenuRespOf), err)
}

func (h *Handler) simpleMenuList(c *gin.Context) {
	status := enums.StatusEnable
	rows, err := h.menusByTenant(c, nil, &status)
	rows = FilterDisableMenus(rows)
	web.Respond(c, web.MapList(rows, func(row model.Menu) MenuSimpleRespVO {
		return MenuSimpleRespVO{ID: web.Long(row.ID), Name: row.Name, ParentID: web.Long(row.ParentID), Type: row.Type}
	}), err)
}

func (h *Handler) getMenu(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetMenu(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*MenuRespVO](c, nil, err)
		return
	}
	resp := MenuRespOf(*row)
	web.Respond(c, &resp, nil)
}

// ---------- 权限 ----------

func (h *Handler) listRoleMenus(c *gin.Context) {
	roleID, err := web.ParamsOf(c).RequiredLong("roleId")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ids, err := h.service.RoleMenuIDs(c.Request.Context(), nil, ts, roleID)
	web.Respond(c, web.LongSet(nonNil(ids)), err)
}

// assignRoleMenu PermissionController#assignRoleMenu：按当前租户的套餐过滤菜单（系统租户过滤掉不存在的菜单）后授权，
// 过滤与授权在同一事务里（见 Service.AssignRoleMenuInTenant）。
func (h *Handler) assignRoleMenu(c *gin.Context) {
	req := &PermissionAssignRoleMenuReqVO{MenuIDs: []*int64{}}
	if err := web.BindJSON(c, req); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.AssignRoleMenuInTenant(c.Request.Context(), ts, web.Operator(c), *req.RoleID, req.MenuIDs))
}

func (h *Handler) assignRoleDataScope(c *gin.Context) {
	req := &PermissionAssignRoleDataScopeReqVO{DataScopeDeptIDs: []*int64{}}
	if err := web.BindJSON(c, req); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateRoleDataScope(c.Request.Context(), web.Operator(c), ts, *req.RoleID, *req.DataScope, req.DataScopeDeptIDs))
}

func (h *Handler) listUserRoles(c *gin.Context) {
	userID, err := web.ParamsOf(c).RequiredLong("userId")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ids, err := h.service.UserRoleIDs(c.Request.Context(), nil, ts, userID)
	web.Respond(c, web.LongSet(nonNil(ids)), err)
}

func (h *Handler) assignUserRole(c *gin.Context) {
	req := &PermissionAssignUserRoleReqVO{RoleIDs: []int64{}}
	if err := web.BindJSON(c, req); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.AssignAdminUserRole(c.Request.Context(), ts, web.Operator(c), *req.UserID, req.RoleIDs, req.RoleIDsHasNull))
}

func nonNil(ids []int64) []int64 {
	if ids == nil {
		return []int64{}
	}
	return ids
}
