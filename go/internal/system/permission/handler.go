package permission

import (
	"errors"
	"net/http"
	"slices"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Handler 管理后台 - 角色、菜单、权限。
type Handler struct {
	service *Service
}

// NewHandler 构造角色、菜单、权限 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。角色导出 Excel 在 Excel 阶段实现。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/role/create", web.RequirePermission("system:role:create"), h.createRole)
	routes.Handle(http.MethodPut, "/system/role/update", web.RequirePermission("system:role:update"), h.updateRole)
	routes.Handle(http.MethodDelete, "/system/role/delete", web.RequirePermission("system:role:delete"), h.deleteRole)
	routes.Handle(http.MethodDelete, "/system/role/delete-list", web.RequirePermission("system:role:delete"), h.deleteRoleList)
	routes.Handle(http.MethodGet, "/system/role/get", web.RequirePermission("system:role:query"), h.getRole)
	routes.Handle(http.MethodGet, "/system/role/page", web.RequirePermission("system:role:query"), h.rolePage)
	routes.Handle(http.MethodGet, "/system/role/list-all-simple", web.Authenticated, h.simpleRoleList)
	routes.Handle(http.MethodGet, "/system/role/simple-list", web.Authenticated, h.simpleRoleList)

	routes.Handle(http.MethodPost, "/system/menu/create", web.RequirePermission("system:menu:create"), h.createMenu)
	routes.Handle(http.MethodPut, "/system/menu/update", web.RequirePermission("system:menu:update"), h.updateMenu)
	routes.Handle(http.MethodDelete, "/system/menu/delete", web.RequirePermission("system:menu:delete"), h.deleteMenu)
	routes.Handle(http.MethodDelete, "/system/menu/delete-list", web.RequirePermission("system:menu:delete"), h.deleteMenuList)
	routes.Handle(http.MethodGet, "/system/menu/list", web.RequirePermission("system:menu:query"), h.menuList)
	routes.Handle(http.MethodGet, "/system/menu/list-all-simple", web.Authenticated, h.simpleMenuList)
	routes.Handle(http.MethodGet, "/system/menu/simple-list", web.Authenticated, h.simpleMenuList)
	routes.Handle(http.MethodGet, "/system/menu/get", web.RequirePermission("system:menu:query"), h.getMenu)

	routes.Handle(http.MethodGet, "/system/permission/list-role-menus", web.RequirePermission("system:permission:assign-role-menu"), h.listRoleMenus)
	routes.Handle(http.MethodPost, "/system/permission/assign-role-menu", web.RequirePermission("system:permission:assign-role-menu"), h.assignRoleMenu)
	routes.Handle(http.MethodPost, "/system/permission/assign-role-data-scope", web.RequirePermission("system:permission:assign-role-data-scope"), h.assignRoleDataScope)
	routes.Handle(http.MethodGet, "/system/permission/list-user-roles", web.RequirePermission("system:permission:assign-user-role"), h.listUserRoles)
	routes.Handle(http.MethodPost, "/system/permission/assign-user-role", web.RequirePermission("system:permission:assign-user-role"), h.assignUserRole)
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
	op := web.OperateRequest(c)
	ctx := c.Request.Context()
	var id int64
	var record operatelog.Record
	err = h.service.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var err error
		id, record, err = h.service.CreateRole(ctx, tx, ts, op.Operator(), req, nil)
		return err
	})
	if err == nil {
		h.service.dispatch(ctx, ts, op, record)
	}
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
	web.RespondTrue(c, h.service.DeleteRoleList(c.Request.Context(), ts, ids))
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

func (h *Handler) rolePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &RolePageReqVO{
		Page: b.Page(false), Name: b.String("name"), Code: b.String("code"), Status: b.Int("status"),
		CreateTime: b.TimeRange("createTime"),
	}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetRolePage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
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
	web.RespondTrue(c, h.service.DeleteMenu(c.Request.Context(), ts, id))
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
	web.RespondTrue(c, h.service.DeleteMenuList(c.Request.Context(), ts, ids))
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

// errMenuIDsNull menuIds 显式传 null 时 Java 在 removeIf 上 NPE，按系统异常返回。
var errMenuIDsNull = errors.New("menuIds 为 null")

// assignRoleMenu PermissionController#assignRoleMenu：先按当前租户的套餐过滤菜单（系统租户过滤掉不存在的菜单），再授权。
func (h *Handler) assignRoleMenu(c *gin.Context) {
	req := &PermissionAssignRoleMenuReqVO{MenuIDs: []int64{}}
	if err := web.BindJSON(c, req); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	allowed, err := h.service.TenantMenuIDs(ctx, nil, ts)
	if err == nil && req.MenuIDs == nil {
		err = errMenuIDsNull
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	menuIDs := slices.DeleteFunc(slices.Clone(req.MenuIDs), func(id int64) bool { return !slices.Contains(allowed, id) })
	web.RespondTrue(c, h.service.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		return h.service.AssignRoleMenu(ctx, tx, ts, web.Operator(c), *req.RoleID, menuIDs)
	}))
}

func (h *Handler) assignRoleDataScope(c *gin.Context) {
	req := &PermissionAssignRoleDataScopeReqVO{DataScopeDeptIDs: []int64{}}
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
	ctx := c.Request.Context()
	web.RespondTrue(c, h.service.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		return h.service.AssignUserRole(ctx, tx, ts, web.Operator(c), *req.UserID, req.RoleIDs)
	}))
}

func nonNil(ids []int64) []int64 {
	if ids == nil {
		return []int64{}
	}
	return ids
}
