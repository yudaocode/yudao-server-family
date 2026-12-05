package permission

import (
	"context"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

type repo struct{}

// selectUserRoleIDs UserRoleMapper#selectListByUserId（带租户）。
func (repo) selectUserRoleIDs(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, userID int64) ([]int64, error) {
	var ids []int64
	query := db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableUserRole), model.TableUserRole)
	err := query.Where("user_id = ?", userID).Order("id").Pluck("role_id", &ids).Error
	return ids, err
}

// selectRolesByIDs RoleMapper#selectByIds（带租户）。
func (repo) selectRolesByIDs(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, ids []int64) ([]model.Role, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	var rows []model.Role
	query := db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableRole), model.TableRole)
	err := query.Where("id IN ?", ids).Order("id").Find(&rows).Error
	return rows, err
}

// selectMenuIDsByRoleIDs RoleMenuMapper#selectListByRoleId（带租户）。
func (repo) selectMenuIDsByRoleIDs(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, roleIDs []int64) ([]int64, error) {
	if len(roleIDs) == 0 {
		return nil, nil
	}
	var ids []int64
	query := db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableRoleMenu), model.TableRoleMenu)
	err := query.Where("role_id IN ?", roleIDs).Order("id").Pluck("menu_id", &ids).Error
	return ids, err
}

// existsRoleMenu 角色是否被授予了任一菜单（带租户）。
func (repo) existsRoleMenu(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, roleIDs, menuIDs []int64) (bool, error) {
	if len(roleIDs) == 0 || len(menuIDs) == 0 {
		return false, nil
	}
	var ids []int64
	query := db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableRoleMenu), model.TableRoleMenu)
	err := query.Where("role_id IN ? AND menu_id IN ?", roleIDs, menuIDs).Limit(1).Pluck("id", &ids).Error
	return len(ids) > 0, err
}

// system_menu 是 Java @TenantIgnore 的 MenuDO，没有 tenant_id 列。
func menuQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableMenu), model.TableMenu)
}

// selectAllMenuIDs MenuMapper#selectList()。
func (repo) selectAllMenuIDs(ctx context.Context, gdb *gorm.DB) ([]int64, error) {
	var ids []int64
	err := menuQuery(ctx, gdb).Order("id").Pluck("id", &ids).Error
	return ids, err
}

// selectMenuIDsByPermission MenuMapper#selectListByPermission。
func (repo) selectMenuIDsByPermission(ctx context.Context, gdb *gorm.DB, permission string) ([]int64, error) {
	var ids []int64
	err := menuQuery(ctx, gdb).Where("permission = ?", permission).Order("id").Pluck("id", &ids).Error
	return ids, err
}

// selectMenusByIDs MenuMapper#selectByIds，按主键升序。
func (repo) selectMenusByIDs(ctx context.Context, gdb *gorm.DB, ids []int64) ([]model.Menu, error) {
	var result []model.Menu
	for start := 0; start < len(ids); start += 1000 {
		end := min(start+1000, len(ids))
		var rows []model.Menu
		if err := menuQuery(ctx, gdb).Where("id IN ?", ids[start:end]).Order("id").Find(&rows).Error; err != nil {
			return nil, err
		}
		result = append(result, rows...)
	}
	return result, nil
}
