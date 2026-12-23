package permission

import (
	"context"
	"slices"
	"sort"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// menuRow 插入 system_menu 的行：可空的列用指针，nil 时不写（取列默认值）。
type menuRow struct {
	ID            int64   `gorm:"column:id;primaryKey"`
	Name          string  `gorm:"column:name"`
	Permission    *string `gorm:"column:permission"`
	Type          int     `gorm:"column:type"`
	Sort          int     `gorm:"column:sort"`
	ParentID      int64   `gorm:"column:parent_id"`
	Path          *string `gorm:"column:path"`
	Icon          *string `gorm:"column:icon"`
	Component     *string `gorm:"column:component"`
	ComponentName *string `gorm:"column:component_name"`
	Status        int     `gorm:"column:status"`
	Visible       *db.Bit `gorm:"column:visible"`
	KeepAlive     *db.Bit `gorm:"column:keep_alive"`
	AlwaysShow    *db.Bit `gorm:"column:always_show"`
	model.Audit
}

// firstMenu 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstMenu(q *gorm.DB) (*model.Menu, error) {
	return db.SelectOne[model.Menu](q)
}

func bitPtr(value *bool) *db.Bit {
	if value == nil {
		return nil
	}
	bit := db.Bit(*value)
	return &bit
}

// initMenuProperty MenuServiceImpl#initMenuProperty：按钮的组件、组件名、图标、路由地址置空串。
func initMenuProperty(req *MenuSaveVO) {
	if req.Type != nil && *req.Type == enums.MenuTypeButton {
		empty := ""
		req.Component, req.ComponentName, req.Icon, req.Path = &empty, &empty, &empty, &empty
	}
}

// CreateMenu MenuServiceImpl#createMenu。
func (s *Service) CreateMenu(ctx context.Context, operator *int64, req *MenuSaveVO) (int64, error) {
	if err := s.validateMenu(ctx, req, nil); err != nil {
		return 0, err
	}
	initMenuProperty(req)
	// MenuServiceImpl#createMenu 用 BeanUtils.toBean 带上请求里的 id（db.AutoID）
	row := &menuRow{
		ID:   db.AutoID(req.ID),
		Name: *req.Name, Permission: req.Permission, Type: int(*req.Type), Sort: int(*req.Sort), ParentID: *req.ParentID,
		Path: req.Path, Icon: req.Icon, Component: req.Component, ComponentName: req.ComponentName, Status: int(*req.Status),
		Visible: bitPtr(req.Visible), KeepAlive: bitPtr(req.KeepAlive), AlwaysShow: bitPtr(req.AlwaysShow),
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableMenu, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateMenu MenuServiceImpl#updateMenu：只写非 null 的字段。
func (s *Service) UpdateMenu(ctx context.Context, operator *int64, req *MenuSaveVO) error {
	var found *model.Menu
	var err error
	if req.ID != nil {
		found, err = s.GetMenu(ctx, *req.ID)
		if err != nil {
			return err
		}
	}
	if found == nil {
		return exception.New(enums.MenuNotExists)
	}
	if err := s.validateMenu(ctx, req, req.ID); err != nil {
		return err
	}
	initMenuProperty(req)
	values := map[string]any{"name": *req.Name, "type": *req.Type, "sort": *req.Sort, "parent_id": *req.ParentID, "status": *req.Status}
	db.SetIfNotNil(values, "permission", req.Permission)
	db.SetIfNotNil(values, "path", req.Path)
	db.SetIfNotNil(values, "icon", req.Icon)
	db.SetIfNotNil(values, "component", req.Component)
	db.SetIfNotNil(values, "component_name", req.ComponentName)
	db.SetIfNotNil(values, "visible", bitPtr(req.Visible))
	db.SetIfNotNil(values, "keep_alive", bitPtr(req.KeepAlive))
	db.SetIfNotNil(values, "always_show", bitPtr(req.AlwaysShow))
	_, err = db.Updates(menuQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

func (s *Service) validateMenu(ctx context.Context, req *MenuSaveVO, id *int64) error {
	if err := s.validateParentMenu(ctx, *req.ParentID, id); err != nil {
		return err
	}
	found, err := firstMenu(menuQuery(ctx, s.db).Where("parent_id = ? AND name = ?", *req.ParentID, *req.Name))
	if err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.MenuNameDuplicate)
	}
	if req.ComponentName == nil || str.IsBlank(*req.ComponentName) {
		return nil
	}
	if found, err = firstMenu(menuQuery(ctx, s.db).Where("component_name = ?", *req.ComponentName)); err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.MenuComponentNameDuplicate)
	}
	return nil
}

// validateParentMenu MenuServiceImpl#validateParentMenu：父菜单存在，且是目录或菜单。
func (s *Service) validateParentMenu(ctx context.Context, parentID int64, childID *int64) error {
	if parentID == enums.MenuIDRoot {
		return nil
	}
	if childID != nil && parentID == *childID {
		return exception.New(enums.MenuParentError)
	}
	parent, err := s.GetMenu(ctx, parentID)
	if err != nil {
		return err
	}
	if parent == nil {
		return exception.New(enums.MenuParentNotExists)
	}
	if parent.Type != enums.MenuTypeDir && parent.Type != enums.MenuTypeMenu {
		return exception.New(enums.MenuParentNotDirOrMenu)
	}
	return nil
}

func (s *Service) countMenuChildren(ctx context.Context, tx *gorm.DB, id int64) (int64, error) {
	var count int64
	err := menuQuery(ctx, tx).Where("parent_id = ?", id).Count(&count).Error
	return count, err
}

// DeleteMenu MenuServiceImpl#deleteMenu：先看子菜单再看是否存在；同一事务里删除当前租户内的角色菜单授权。
func (s *Service) DeleteMenu(ctx context.Context, operator *int64, ts tenant.Scope, id int64) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		count, err := s.countMenuChildren(ctx, tx, id)
		if err != nil {
			return err
		}
		if count > 0 {
			return exception.New(enums.MenuExistsChildren)
		}
		found, err := firstMenu(menuQuery(ctx, tx).Where("id = ?", id))
		if err != nil {
			return err
		}
		if found == nil {
			return exception.New(enums.MenuNotExists)
		}
		if _, err := db.MarkDeletedBy(menuQuery(ctx, tx).Where("id = ?", id), model.TableMenu, operator); err != nil {
			return err
		}
		return s.processMenuDeleted(ctx, tx, ts, id)
	})
}

// DeleteMenuList MenuServiceImpl#deleteMenuList。
//
// ids 含 null 成员时，Java 检查子菜单（parent_id = NULL 计数为 0）、删除之后，在 processMenuDeleted(null) 的
// @CacheEvict(key = "#menuId") 上因缓存键为 null 抛 IllegalArgumentException，整体回滚、按系统异常返回。
func (s *Service) DeleteMenuList(ctx context.Context, operator *int64, ts tenant.Scope, list web.LongList) error {
	ids := list.Values
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		for _, id := range ids {
			count, err := s.countMenuChildren(ctx, tx, id)
			if err != nil {
				return err
			}
			if count > 0 {
				return exception.New(enums.MenuExistsChildren)
			}
		}
		if list.HasNull() {
			return errNullMenuID
		}
		if _, err := db.MarkDeletedBy(menuQuery(ctx, tx).Where("id IN ?", ids), model.TableMenu, operator); err != nil {
			return err
		}
		for _, id := range ids {
			if err := s.processMenuDeleted(ctx, tx, ts, id); err != nil {
				return err
			}
		}
		return nil
	})
}

// GetMenu MenuServiceImpl#getMenu。
func (s *Service) GetMenu(ctx context.Context, id int64) (*model.Menu, error) {
	return firstMenu(menuQuery(ctx, s.db).Where("id = ?", id))
}

// GetMenuListByTenant MenuServiceImpl#getMenuListByTenant：登录用户在自己的租户里是超级管理员时返回全部，否则只保留当前
// 租户（含切换后的访问租户）套餐里的菜单；结果按 sort 稳定排序（MenuController 排序）。
func (s *Service) GetMenuListByTenant(ctx context.Context, ts tenant.Scope, userID, userTenantID int64, name *string, status *int) ([]model.Menu, error) {
	var menus []model.Menu
	q := db.LikeIfPresent(menuQuery(ctx, s.db), "name", name)
	q = db.EqIfPresent(q, "status", status)
	if err := q.Order("id").Find(&menus).Error; err != nil {
		return nil, err
	}
	superAdmin, err := s.HasAnyRoles(ctx, tenant.Of(userTenantID), userID, enums.RoleCodeSuperAdmin)
	if err != nil {
		return nil, err
	}
	if !superAdmin {
		allowed, err := s.TenantMenuIDs(ctx, nil, ts)
		if err != nil {
			return nil, err
		}
		menus = slices.DeleteFunc(menus, func(menu model.Menu) bool { return !slices.Contains(allowed, menu.ID) })
	}
	sort.SliceStable(menus, func(i, j int) bool { return menus[i].Sort < menus[j].Sort })
	return menus, nil
}

// TenantMenuIDs TenantServiceImpl#handleTenantMenu 的菜单范围：系统租户（套餐编号 0）为全部菜单，其它租户为套餐的菜单。
// 租户或套餐不存在时 Java 抛 NPE，这里按系统异常返回。
// 套餐菜单里的 null 成员不对应任何菜单，这里只返回有效编号。
func (s *Service) TenantMenuIDs(ctx context.Context, tx *gorm.DB, ts tenant.Scope) ([]int64, error) {
	ids, _, err := s.tenantMenuIDs(ctx, s.orDB(tx), ts, false)
	return ids, err
}

// tenantMenuIDs lock 时对租户行、套餐行加共享锁（FOR SHARE），与租户换套餐、套餐改菜单的写锁串行。
// hasNull 为套餐的 menu_ids 含 null 成员（Java 的菜单集合里带着 null，CollUtil.contains(menuIds, null) 为真）。
func (s *Service) tenantMenuIDs(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, lock bool) (ids []int64, hasNull bool, err error) {
	tenantID, ok := ts.ID()
	if !ok {
		return nil, false, errNoTenant
	}
	shared := func(query *gorm.DB) *gorm.DB {
		if lock {
			return query.Clauses(clause.Locking{Strength: clause.LockingStrengthShare})
		}
		return query
	}
	var tenants []model.Tenant
	if err := shared(db.NotDeleted(gdb.WithContext(ctx).Table(model.TableTenant), model.TableTenant).
		Where("id = ?", tenantID).Limit(1)).Find(&tenants).Error; err != nil {
		return nil, false, err
	}
	if len(tenants) == 0 {
		return nil, false, errTenantMissing
	}
	if tenants[0].PackageID == model.PackageIDSystem {
		ids, err := s.repo.selectAllMenuIDs(ctx, gdb)
		return ids, false, err
	}
	var packages []model.TenantPackage
	if err := shared(db.NotDeleted(gdb.WithContext(ctx).Table(model.TableTenantPackage), model.TableTenantPackage).
		Where("id = ?", tenants[0].PackageID).Limit(1)).Find(&packages).Error; err != nil {
		return nil, false, err
	}
	if len(packages) == 0 {
		return nil, false, errPackageMissing
	}
	return packages[0].MenuIDs.IDs(), packages[0].MenuIDs.HasNull(), nil
}
