package permission

import (
	"context"
	"errors"
	"log/slog"
	"slices"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

var (
	errNoTenant       = errors.New("没有租户上下文（TenantContextHolder.getRequiredTenantId）")
	errTenantMissing  = errors.New("当前租户不存在")
	errPackageMissing = errors.New("租户套餐不存在")
	errUserMissing    = errors.New("数据权限的用户不存在")
	// errMenuIDsNull menuIds 显式传 null 时 Java 在 removeIf 上 NPE，按系统异常返回。
	errMenuIDsNull = errors.New("menuIds 为 null")
	// errNullMenuID 批量删除菜单的 ids 含 null 成员（Java 清理缓存时键为 null）。
	errNullMenuID = errors.New("批量删除菜单的编号含 null（缓存键为 null）")
	// errNullRoleID 分配用户角色的 roleIds 含 null 成员（Java 插入 role_id 为 NULL 的行失败）。
	errNullRoleID = errors.New("分配用户角色的 roleIds 含 null（role_id 不能为空）")
)

// ErrNullMenuMember 授予角色的菜单含 null 成员：Java 插入 menu_id 为 NULL 的 system_role_menu 行失败、整体回滚（套餐的
// menu_ids 含 null 时创建租户、租户换套餐、套餐改菜单传播到租户管理员都会走到）。按系统异常返回。
var ErrNullMenuMember = errors.New("角色菜单含 null（menu_id 不能为空）")

func roleMenuQuery(ctx context.Context, tx *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableRoleMenu), model.TableRoleMenu)
}

func userRoleQuery(ctx context.Context, tx *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableUserRole), model.TableUserRole)
}

// subtract CollUtil.subtract：a 中不在 b 里的元素（保持 a 的顺序）。
func subtract(a, b []int64) []int64 {
	var result []int64
	for _, item := range a {
		if !slices.Contains(b, item) {
			result = append(result, item)
		}
	}
	return result
}

// AssignRoleMenu PermissionServiceImpl#assignRoleMenu：在调用方事务里按差集新增、删除角色的菜单授权；不校验角色与菜单是否存在。
func (s *Service) AssignRoleMenu(ctx context.Context, tx *gorm.DB, ts tenant.Scope, operator *int64, roleID int64, menuIDs []int64) error {
	var dbMenuIDs []int64
	if err := roleMenuQuery(ctx, tx, ts).Where("role_id = ?", roleID).Order("id").Pluck("menu_id", &dbMenuIDs).Error; err != nil {
		return err
	}
	wanted := db.HashSetOrder(menuIDs)
	current := db.HashSetOrder(dbMenuIDs)
	tenantID, err := ts.InsertID()
	if err != nil {
		return err
	}
	for _, menuID := range subtract(wanted, current) {
		row := &model.RoleMenu{RoleID: roleID, MenuID: menuID, TenantID: tenantID}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableRoleMenu, row, operator); err != nil {
			return err
		}
	}
	if removed := subtract(current, wanted); len(removed) > 0 {
		if _, err := db.MarkDeleted(roleMenuQuery(ctx, tx, ts).Where("role_id = ? AND menu_id IN ?", roleID, removed), model.TableRoleMenu); err != nil {
			return err
		}
	}
	return nil
}

// AssignRoleMenuInTenant PermissionController#assignRoleMenu + PermissionServiceImpl#assignRoleMenu：在同一事务里按当前
// 租户的菜单范围过滤后授权（系统租户过滤掉不存在的菜单）。menuIDs 为 nil（显式 null）时 Java 在 removeIf 上 NPE。
//
// 一致性（Go 增强，Java 在事务外过滤）：READ_COMMITTED 事务里先对租户行、套餐行加共享锁再读菜单范围，然后写角色菜单。
// 并发的套餐缩减、租户换套餐先持有对应行的写锁：它先提交时这里读到新范围；这里先提交时它等锁之后（同样
// READ_COMMITTED）读到这里写入的授权并按新范围收回。锁序为租户行 → 套餐行 → 角色菜单行。
//
// 请求里的 null 成员按 removeIf(!CollUtil.contains(租户菜单, null)) 处理：租户菜单不含 null 时去掉；套餐的 menu_ids 含 null 时
// 留下，Java 随后插入 menu_id 为 NULL 的授权失败、整体回滚，这里不写库直接按系统异常返回。
func (s *Service) AssignRoleMenuInTenant(ctx context.Context, ts tenant.Scope, operator *int64, roleID int64, menuIDs []*int64) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		allowed, allowsNull, err := s.tenantMenuIDs(ctx, tx, ts, true)
		if err != nil {
			return err
		}
		if menuIDs == nil {
			return errMenuIDsNull
		}
		var filtered []int64
		for _, id := range menuIDs {
			switch {
			case id == nil && allowsNull:
				return ErrNullMenuMember
			case id != nil && slices.Contains(allowed, *id):
				filtered = append(filtered, *id)
			}
		}
		return s.AssignRoleMenu(ctx, tx, ts, operator, roleID, filtered)
	}, db.ReadCommitted)
}

// AssignAdminUserRole PermissionController#assignUserRole → PermissionServiceImpl#assignUserRole（@DSTransactional）：独立事务。
// roleIDs 含 null 成员时 Java 插入 role_id 为 NULL 的行失败、整体回滚，这里不写库直接按系统异常返回。
func (s *Service) AssignAdminUserRole(ctx context.Context, ts tenant.Scope, operator *int64, userID int64, roleIDs []int64, hasNull bool) error {
	if hasNull {
		return errNullRoleID
	}
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		return s.AssignUserRole(ctx, tx, ts, operator, userID, roleIDs)
	})
}

// AssignUserRole PermissionServiceImpl#assignUserRole：在调用方事务里按差集新增、删除用户的角色；不校验用户与角色是否存在。
func (s *Service) AssignUserRole(ctx context.Context, tx *gorm.DB, ts tenant.Scope, operator *int64, userID int64, roleIDs []int64) error {
	var dbRoleIDs []int64
	if err := userRoleQuery(ctx, tx, ts).Where("user_id = ?", userID).Order("id").Pluck("role_id", &dbRoleIDs).Error; err != nil {
		return err
	}
	wanted := db.HashSetOrder(roleIDs)
	current := db.HashSetOrder(dbRoleIDs)
	tenantID, err := ts.InsertID()
	if err != nil {
		return err
	}
	for _, roleID := range subtract(wanted, current) {
		row := &model.UserRole{UserID: userID, RoleID: roleID, TenantID: tenantID}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableUserRole, row, operator); err != nil {
			return err
		}
	}
	if removed := subtract(current, wanted); len(removed) > 0 {
		if _, err := db.MarkDeleted(userRoleQuery(ctx, tx, ts).Where("user_id = ? AND role_id IN ?", userID, removed), model.TableUserRole); err != nil {
			return err
		}
	}
	return nil
}

// processRoleDeleted PermissionServiceImpl#processRoleDeleted。
func (s *Service) processRoleDeleted(ctx context.Context, tx *gorm.DB, ts tenant.Scope, roleID int64) error {
	if _, err := db.MarkDeleted(userRoleQuery(ctx, tx, ts).Where("role_id = ?", roleID), model.TableUserRole); err != nil {
		return err
	}
	_, err := db.MarkDeleted(roleMenuQuery(ctx, tx, ts).Where("role_id = ?", roleID), model.TableRoleMenu)
	return err
}

// processMenuDeleted PermissionServiceImpl#processMenuDeleted：system_role_menu 带租户，只删除当前租户的授权（与 Java 一致）。
func (s *Service) processMenuDeleted(ctx context.Context, tx *gorm.DB, ts tenant.Scope, menuID int64) error {
	_, err := db.MarkDeleted(roleMenuQuery(ctx, tx, ts).Where("menu_id = ?", menuID), model.TableRoleMenu)
	return err
}

// ProcessUserDeleted PermissionServiceImpl#processUserDeleted。
func (s *Service) ProcessUserDeleted(ctx context.Context, tx *gorm.DB, ts tenant.Scope, userID int64) error {
	_, err := db.MarkDeleted(userRoleQuery(ctx, tx, ts).Where("user_id = ?", userID), model.TableUserRole)
	return err
}

// UserIDsByRoleID PermissionServiceImpl#getUserRoleIdListByRoleId。
func (s *Service) UserIDsByRoleID(ctx context.Context, ts tenant.Scope, roleID int64) ([]int64, error) {
	var ids []int64
	err := userRoleQuery(ctx, s.db, ts).Where("role_id = ?", roleID).Order("id").Pluck("user_id", &ids).Error
	return db.HashSetOrder(ids), err
}

// UserRoleIDs PermissionServiceImpl#getUserRoleIdListByUserId：按 Java HashSet 的顺序。
func (s *Service) UserRoleIDs(ctx context.Context, tx *gorm.DB, ts tenant.Scope, userID int64) ([]int64, error) {
	ids, err := s.repo.selectUserRoleIDs(ctx, s.orDB(tx), ts, userID)
	return db.HashSetOrder(ids), err
}

// RoleMenuIDs PermissionServiceImpl#getRoleMenuListByRoleId(roleId)：角色是超级管理员（不看状态）时为全部菜单。
func (s *Service) RoleMenuIDs(ctx context.Context, tx *gorm.DB, ts tenant.Scope, roleID int64) ([]int64, error) {
	role, err := s.GetRole(ctx, tx, ts, roleID)
	if err != nil {
		return nil, err
	}
	if role != nil && role.Code == enums.RoleCodeSuperAdmin {
		ids, err := s.repo.selectAllMenuIDs(ctx, s.orDB(tx))
		return db.HashSetOrder(ids), err
	}
	ids, err := s.repo.selectMenuIDsByRoleIDs(ctx, s.orDB(tx), ts, []int64{roleID})
	return db.HashSetOrder(ids), err
}

// RolesByIDs RoleServiceImpl#getRoleListFromCache(ids)：按 ids 的顺序，跳过不存在的角色（不看状态）。
func (s *Service) RolesByIDs(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ids []int64) ([]model.Role, error) {
	rows, err := s.repo.selectRolesByIDs(ctx, s.orDB(tx), ts, ids)
	if err != nil {
		return nil, err
	}
	byID := make(map[int64]model.Role, len(rows))
	for _, row := range rows {
		byID[row.ID] = row
	}
	result := make([]model.Role, 0, len(ids))
	for _, id := range ids {
		if role, ok := byID[id]; ok {
			result = append(result, role)
		}
	}
	return result, nil
}

// HasAnyRoles PermissionServiceImpl#hasAnyRoles：用户的开启角色里有任一角色标识。
func (s *Service) HasAnyRoles(ctx context.Context, ts tenant.Scope, userID int64, codes ...string) (bool, error) {
	if len(codes) == 0 {
		return true, nil
	}
	roles, err := s.GetEnableUserRoleList(ctx, ts, userID)
	if err != nil {
		return false, err
	}
	for _, role := range roles {
		if slices.Contains(codes, role.Code) {
			return true, nil
		}
	}
	return false, nil
}

// GetDeptDataPermission PermissionServiceImpl#getDeptDataPermission（@DataPermission(enable = false)）。
func (s *Service) GetDeptDataPermission(ctx context.Context, ts tenant.Scope, userID int64) (datapermission.DeptDataPermission, error) {
	var result datapermission.DeptDataPermission
	roles, err := s.GetEnableUserRoleList(ctx, ts, userID)
	if err != nil {
		return result, err
	}
	if len(roles) == 0 {
		result.Self = true
		return result, nil
	}
	loaded := false
	var userDeptID *int64
	deptID := func() (*int64, error) {
		if loaded {
			return userDeptID, nil
		}
		var users []model.AdminUser
		if err := db.NotDeleted(ts.Table(s.db.WithContext(ctx), model.TableUsers), model.TableUsers).
			Where("id = ?", userID).Limit(1).Find(&users).Error; err != nil {
			return nil, err
		}
		if len(users) == 0 {
			return nil, errUserMissing
		}
		loaded, userDeptID = true, users[0].DeptID
		return userDeptID, nil
	}
	add := func(ids ...int64) {
		for _, id := range ids {
			if !slices.Contains(result.DeptIDs, id) {
				result.DeptIDs = append(result.DeptIDs, id)
			}
		}
	}
	for _, role := range roles {
		switch role.DataScope {
		case enums.DataScopeAll:
			result.All = true
		case enums.DataScopeDeptCustom:
			// CollUtil.addAll 把 null 成员也放进 HashSet，拼条件时才失败（见 DeptDataPermission.NullDept）
			add(role.DataScopeDeptIDs.IDs()...)
			result.NullDept = result.NullDept || role.DataScopeDeptIDs.HasNull()
			id, err := deptID()
			if err != nil {
				return result, err
			}
			if id != nil {
				add(*id)
			}
		case enums.DataScopeDeptOnly:
			id, err := deptID()
			if err != nil {
				return result, err
			}
			if id != nil {
				add(*id)
			}
		case enums.DataScopeDeptAndChild:
			id, err := deptID()
			if err != nil {
				return result, err
			}
			if id == nil {
				continue
			}
			children, err := s.depts.GetChildDeptIDListFromCache(ctx, ts, *id)
			if err != nil {
				return result, err
			}
			add(children...)
			add(*id)
		case enums.DataScopeSelf:
			result.Self = true
		default:
			slog.Error("数据范围无法处理", "userId", userID, "roleId", role.ID, "dataScope", role.DataScope)
		}
	}
	return result, nil
}
