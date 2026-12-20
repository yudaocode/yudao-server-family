// Package permission 角色、菜单、授权与部门数据权限，对应 Java PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl
// 及 RoleController、MenuController、PermissionController。
//
// 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存 1 小时；
// 首版每次查库，角色与授权变更提交后立即生效。
package permission

import (
	"context"
	"slices"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/dept"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 权限服务。
type Service struct {
	db    *gorm.DB
	repo  repo
	depts *dept.Service
	logs  operatelog.Writer
}

// NewService 构造权限服务；logs 写角色的操作日志。
func NewService(gdb *gorm.DB, depts *dept.Service, logs operatelog.Writer) *Service {
	return &Service{db: gdb, depts: depts, logs: logs}
}

// GetUserRoleIDListByUserID PermissionServiceImpl#getUserRoleIdListByUserId。
func (s *Service) GetUserRoleIDListByUserID(ctx context.Context, scope tenant.Scope, userID int64) ([]int64, error) {
	ids, err := s.repo.selectUserRoleIDs(ctx, s.db, scope, userID)
	return distinct(ids), err
}

// GetRoleList RoleServiceImpl#getRoleList(ids)。
func (s *Service) GetRoleList(ctx context.Context, scope tenant.Scope, ids []int64) ([]model.Role, error) {
	return s.repo.selectRolesByIDs(ctx, s.db, scope, ids)
}

// GetEnableUserRoleList 用户的启用角色（getEnableUserRoleListByUserIdFromCache）。
func (s *Service) GetEnableUserRoleList(ctx context.Context, scope tenant.Scope, userID int64) ([]model.Role, error) {
	ids, err := s.GetUserRoleIDListByUserID(ctx, scope, userID)
	if err != nil {
		return nil, err
	}
	roles, err := s.GetRoleList(ctx, scope, ids)
	if err != nil {
		return nil, err
	}
	return EnableRoles(roles), nil
}

// EnableRoles 去掉禁用的角色。
func EnableRoles(roles []model.Role) []model.Role {
	return slices.DeleteFunc(roles, func(role model.Role) bool { return role.Status != commonenums.StatusEnable })
}

func hasAnySuperAdmin(roles []model.Role) bool {
	return slices.ContainsFunc(roles, func(role model.Role) bool { return role.Code == enums.RoleCodeSuperAdmin })
}

// HasAnyPermissions PermissionServiceImpl#hasAnyPermissions：权限为空时通过；没有启用角色时拒绝；
// 任一权限对应的菜单授予了用户任一角色时通过；否则看是否有超级管理员角色。不看菜单状态（与 Java 一致）。
func (s *Service) HasAnyPermissions(ctx context.Context, scope tenant.Scope, userID int64, permissions ...string) (bool, error) {
	if len(permissions) == 0 {
		return true, nil
	}
	roles, err := s.GetEnableUserRoleList(ctx, scope, userID)
	if err != nil || len(roles) == 0 {
		return false, err
	}
	roleIDs := make([]int64, 0, len(roles))
	for _, role := range roles {
		roleIDs = append(roleIDs, role.ID)
	}
	for _, permission := range permissions {
		menuIDs, err := s.repo.selectMenuIDsByPermission(ctx, s.db, permission)
		if err != nil {
			return false, err
		}
		granted, err := s.repo.existsRoleMenu(ctx, s.db, scope, roleIDs, menuIDs)
		if err != nil {
			return false, err
		}
		if granted {
			return true, nil
		}
	}
	return hasAnySuperAdmin(roles), nil
}

// GetRoleMenuListByRoleID PermissionServiceImpl#getRoleMenuListByRoleId：超级管理员取全部菜单，否则取角色授予的菜单。
func (s *Service) GetRoleMenuListByRoleID(ctx context.Context, scope tenant.Scope, roles []model.Role) ([]int64, error) {
	if len(roles) == 0 {
		return nil, nil
	}
	if hasAnySuperAdmin(roles) {
		return s.repo.selectAllMenuIDs(ctx, s.db)
	}
	roleIDs := make([]int64, 0, len(roles))
	for _, role := range roles {
		roleIDs = append(roleIDs, role.ID)
	}
	ids, err := s.repo.selectMenuIDsByRoleIDs(ctx, s.db, scope, roleIDs)
	return distinct(ids), err
}

// GetMenuList MenuServiceImpl#getMenuList(ids)。
func (s *Service) GetMenuList(ctx context.Context, ids []int64) ([]model.Menu, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	return s.repo.selectMenusByIDs(ctx, s.db, ids)
}

// FilterDisableMenus MenuServiceImpl#filterDisableMenus：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。
func FilterDisableMenus(menus []model.Menu) []model.Menu {
	byID := make(map[int64]*model.Menu, len(menus))
	for i := range menus {
		byID[menus[i].ID] = &menus[i]
	}
	cache := map[int64]bool{}
	var disabled func(menu *model.Menu, depth int) bool
	disabled = func(menu *model.Menu, depth int) bool {
		if result, ok := cache[menu.ID]; ok {
			return result
		}
		var result bool
		switch {
		case menu.Status == commonenums.StatusDisable || depth > len(byID):
			result = true
		case menu.ParentID == enums.MenuIDRoot:
			result = false
		default:
			parent, ok := byID[menu.ParentID]
			result = !ok || disabled(parent, depth+1)
		}
		cache[menu.ID] = result
		return result
	}
	result := make([]model.Menu, 0, len(menus))
	for i := range menus {
		if !disabled(&menus[i], 0) {
			result = append(result, menus[i])
		}
	}
	return result
}

func distinct(ids []int64) []int64 {
	seen := make(map[int64]bool, len(ids))
	result := ids[:0]
	for _, id := range ids {
		if !seen[id] {
			seen[id] = true
			result = append(result, id)
		}
	}
	return result
}
