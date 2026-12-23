package tenant

import (
	"context"
	"errors"
	"log/slog"
	"slices"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/operatelog"
	ftenant "yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/permission"
	"yudao-server-family/go/internal/system/user"
)

// Deps 租户管理用到的其它服务。
type Deps struct {
	Users       *user.Service
	Permissions *permission.Service
	Logs        operatelog.Writer
}

// SetDeps 注入租户管理用到的服务。
func (s *Service) SetDeps(deps Deps) {
	s.deps = deps
}

// createIgnore TenantServiceImpl#createTenant 标注 @DataPermission(enable = false)。
var createIgnore = datapermission.Ignore("TenantServiceImpl#createTenant @DataPermission(enable = false)")

// errRoleTenantMismatch TenantServiceImpl#updateTenantRoleMenu 的 Assert。
var errRoleTenantMismatch = errors.New("角色租户不匹配")

// CreateTenant TenantServiceImpl#createTenant：一个事务里插入租户，在新租户里创建租户管理员角色（授予套餐菜单）与管理员
// 账号并授角色，最后回写联系人；任一步失败全部回滚。提交后写新租户里的「创建角色」「创建用户」操作日志。
func (s *Service) CreateTenant(ctx context.Context, op operatelog.Request, req *TenantSaveReqVO) (int64, error) {
	var tenantID int64
	var records []operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := s.validTenantNameDuplicate(ctx, tx, *req.Name, nil); err != nil {
			return err
		}
		if err := s.validTenantWebsiteDuplicate(ctx, tx, req.Websites, nil); err != nil {
			return err
		}
		pkg, err := s.ValidTenantPackage(ctx, tx, *req.PackageID)
		if err != nil {
			return err
		}
		// TenantServiceImpl#createTenant 用 BeanUtils.toBean 带上请求里的 id（db.AutoID）
		row := &tenantRow{
			ID:   db.AutoID(req.ID),
			Name: *req.Name, ContactName: *req.ContactName, ContactMobile: req.ContactMobile, Status: int(*req.Status),
			Websites: websitesText(req.Websites), PackageID: *req.PackageID, ExpireTime: req.ExpireTime.Round(time.Microsecond), AccountCount: int(*req.AccountCount),
		}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableTenant, row, op.Operator()); err != nil {
			return err
		}
		if err := db.CheckGeneratedKey(row.ID); err != nil {
			return err
		}
		tenantID = row.ID
		scope := ftenant.Of(row.ID)
		// createRole
		name, code, remark := enums.RoleNameTenantAdmin, enums.RoleCodeTenantAdmin, "系统自动生成"
		sort := int32(0)
		roleType := enums.RoleTypeSystem
		roleID, roleRecord, err := s.deps.Permissions.CreateRole(ctx, tx, scope, op.Operator(),
			&permission.RoleSaveReqVO{Name: &name, Code: &code, Sort: &sort, Remark: &remark}, &roleType)
		if err != nil {
			return err
		}
		records = append(records, roleRecord)
		// 套餐菜单含 null：Java 插入 menu_id 为 NULL 的角色菜单失败，整个创建回滚
		if pkg.MenuIDs.HasNull() {
			return permission.ErrNullMenuMember
		}
		if err := s.deps.Permissions.AssignRoleMenu(ctx, tx, scope, op.Operator(), roleID, pkg.MenuIDs.IDs()); err != nil {
			return err
		}
		// createUser（TenantConvert#convert02）
		userID, userRecord, err := s.deps.Users.CreateUser(ctx, tx, scope, createIgnore, op.Operator(), &user.UserSaveReqVO{
			Username: req.Username, Password: req.Password, Nickname: req.ContactName, Mobile: req.ContactMobile,
		})
		if err != nil {
			return err
		}
		if userRecord != nil {
			records = append(records, *userRecord)
		}
		if err := s.deps.Permissions.AssignUserRole(ctx, tx, scope, op.Operator(), userID, []int64{roleID}); err != nil {
			return err
		}
		_, err = db.Updates(s.repo.query(ctx, tx).Where("id = ?", row.ID), map[string]any{"contact_user_id": userID}, op.Operator())
		return err
	})
	if err != nil {
		return 0, err
	}
	operatelog.Dispatch(ctx, s.deps.Logs, tenantID, op, records...)
	return tenantID, nil
}

// tenantRow 插入 system_tenant 的行：可空的列用指针，nil 时不写。
type tenantRow struct {
	ID            int64         `gorm:"column:id;primaryKey"`
	Name          string        `gorm:"column:name"`
	ContactName   string        `gorm:"column:contact_name"`
	ContactMobile *string       `gorm:"column:contact_mobile"`
	Status        int           `gorm:"column:status"`
	Websites      db.StringList `gorm:"column:websites"`
	PackageID     int64         `gorm:"column:package_id"`
	ExpireTime    time.Time     `gorm:"column:expire_time"`
	AccountCount  int           `gorm:"column:account_count"`
	model.Audit
}

// UpdateTenant TenantServiceImpl#updateTenant：只写非 null 的字段；套餐变化时同一事务里按新套餐调整该租户各角色的菜单。
// 一致性（Go 增强）：READ_COMMITTED，先锁租户行（FOR UPDATE），再按编号升序对原套餐、新套餐行加共享锁（FOR SHARE），
// 与角色菜单分配（Permission.AssignRoleMenuInTenant）、两个套餐的改菜单都串行，等锁后读到对方已提交的授权。
func (s *Service) UpdateTenant(ctx context.Context, operator *int64, req *TenantSaveReqVO) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		old, err := s.validateUpdateTenant(ctx, tx, req.ID, true)
		if err != nil {
			return err
		}
		if err := s.validTenantNameDuplicate(ctx, tx, *req.Name, req.ID); err != nil {
			return err
		}
		if err := s.validTenantWebsiteDuplicate(ctx, tx, req.Websites, req.ID); err != nil {
			return err
		}
		pkg, err := s.lockPackagesForUpdate(ctx, tx, old.PackageID, *req.PackageID)
		if err != nil {
			return err
		}
		values := map[string]any{
			"name": *req.Name, "contact_name": *req.ContactName, "status": *req.Status, "package_id": *req.PackageID,
			"expire_time": req.ExpireTime.Round(time.Microsecond), "account_count": *req.AccountCount,
		}
		db.SetIfNotNil(values, "contact_mobile", req.ContactMobile)
		if req.Websites != nil {
			values["websites"] = websitesText(req.Websites)
		}
		if _, err := db.Updates(s.repo.query(ctx, tx).Where("id = ?", old.ID), values, operator); err != nil {
			return err
		}
		if old.PackageID != *req.PackageID {
			return s.updateTenantRoleMenu(ctx, tx, operator, old.ID, pkg.MenuIDs)
		}
		return nil
	}, db.ReadCommitted)
}

// updateTenantRoleMenu TenantServiceImpl#updateTenantRoleMenu：租户管理员角色的菜单改为套餐菜单，其它角色取与套餐菜单的交集。
// 套餐菜单含 null 时，租户管理员那一步要插入 menu_id 为 NULL 的授权（库里不会有 null，差集总带着它），Java 失败回滚；
// 其它角色取交集只剩有效编号。
func (s *Service) updateTenantRoleMenu(ctx context.Context, tx *gorm.DB, operator *int64, tenantID int64, menuSet db.NullableLongSet) error {
	menuIDs := menuSet.IDs()
	scope := ftenant.Of(tenantID)
	roles, err := s.deps.Permissions.GetAllRoles(ctx, tx, scope)
	if err != nil {
		return err
	}
	for _, role := range roles {
		if role.TenantID != tenantID {
			return errRoleTenantMismatch
		}
	}
	for _, role := range roles {
		if role.Code == enums.RoleCodeTenantAdmin {
			if menuSet.HasNull() {
				return permission.ErrNullMenuMember
			}
			if err := s.deps.Permissions.AssignRoleMenu(ctx, tx, scope, operator, role.ID, menuIDs); err != nil {
				return err
			}
			slog.Info("租户管理员的菜单改为套餐菜单", "roleId", role.ID, "tenantId", tenantID)
			continue
		}
		current, err := s.deps.Permissions.RoleMenuIDs(ctx, tx, scope, role.ID)
		if err != nil {
			return err
		}
		kept := slices.DeleteFunc(current, func(id int64) bool { return !slices.Contains(menuIDs, id) })
		if err := s.deps.Permissions.AssignRoleMenu(ctx, tx, scope, operator, role.ID, kept); err != nil {
			return err
		}
		slog.Info("角色的菜单与套餐取交集", "roleId", role.ID, "tenantId", tenantID)
	}
	return nil
}

// DeleteTenant TenantServiceImpl#deleteTenant。
func (s *Service) DeleteTenant(ctx context.Context, id int64, operator *int64) error {
	if _, err := s.validateUpdateTenant(ctx, s.db, &id, false); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(s.repo.query(ctx, s.db).Where("id = ?", id), model.TableTenant, operator)
	return err
}

// DeleteTenantList TenantServiceImpl#deleteTenantList：按顺序校验，null 成员报「租户不存在」（selectById(null) 为 null）。
func (s *Service) DeleteTenantList(ctx context.Context, list web.LongList, operator *int64) error {
	ids := list.Values
	for _, id := range list.BeforeNull() {
		if _, err := s.validateUpdateTenant(ctx, s.db, &id, false); err != nil {
			return err
		}
	}
	if list.HasNull() {
		return exception.New(enums.TenantNotExists)
	}
	_, err := db.MarkDeletedBy(s.repo.query(ctx, s.db).Where("id IN ?", ids), model.TableTenant, operator)
	return err
}

// validateUpdateTenant TenantServiceImpl#validateUpdateTenant：存在且不是系统租户；lock 时对租户行加排他锁（事务里调用）。
func (s *Service) validateUpdateTenant(ctx context.Context, tx *gorm.DB, id *int64, lock bool) (*model.Tenant, error) {
	if id == nil {
		return nil, exception.New(enums.TenantNotExists)
	}
	query := tx
	if lock {
		query = tx.Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate})
	}
	found, err := s.repo.selectByID(ctx, query, *id)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.TenantNotExists)
	}
	if found.PackageID == model.PackageIDSystem {
		return nil, exception.New(enums.TenantCanNotUpdateSystem)
	}
	return found, nil
}

func (s *Service) validTenantNameDuplicate(ctx context.Context, tx *gorm.DB, name string, id *int64) error {
	rows, err := s.repo.selectByName(ctx, tx, name)
	if err != nil || len(rows) == 0 {
		return err
	}
	if len(rows) > 1 {
		return db.ErrTooManyResults // TenantMapper#selectByName 是 selectOne
	}
	if id == nil || rows[0].ID != *id {
		return exception.New(enums.TenantNameDuplicate, name)
	}
	return nil
}

// websitesText 写库的域名列表：StringListTypeHandler 用 CollUtil.join 连接，null 成员写成文本 null。
func websitesText(websites []*string) db.StringList {
	if websites == nil {
		return nil
	}
	result := make(db.StringList, len(websites))
	for i, website := range websites {
		if website == nil {
			result[i] = "null"
		} else {
			result[i] = *website
		}
	}
	return result
}

// validTenantWebsiteDuplicate TenantServiceImpl#validTenantWebsiteDuplicate：null 成员 FIND_IN_SET(NULL, …) 查不到行，跳过。
func (s *Service) validTenantWebsiteDuplicate(ctx context.Context, tx *gorm.DB, websites []*string, excludeID *int64) error {
	for _, item := range websites {
		if item == nil {
			continue
		}
		website := *item
		rows, err := s.repo.selectListByWebsite(ctx, tx, website)
		if err != nil {
			return err
		}
		if excludeID != nil {
			rows = slices.DeleteFunc(rows, func(row model.Tenant) bool { return row.ID == *excludeID })
		}
		if len(rows) > 0 {
			return exception.New(enums.TenantWebsiteDuplicate, website)
		}
	}
	return nil
}

// GetTenant TenantServiceImpl#getTenant。
func (s *Service) GetTenant(ctx context.Context, id int64) (*model.Tenant, error) {
	return s.repo.selectByID(ctx, s.db, id)
}

// GetTenantPage TenantMapper#selectPage。
func (s *Service) GetTenantPage(ctx context.Context, req *TenantPageReqVO) (web.PageResult[TenantRespVO], error) {
	var rows []model.Tenant
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(s.repo.query(ctx, s.db), "name", req.Name)
		q = db.LikeIfPresent(q, "contact_name", req.ContactName)
		q = db.LikeIfPresent(q, "contact_mobile", req.ContactMobile)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[TenantRespVO]{}, err
	}
	return web.MapPage(total, rows, TenantRespOf), nil
}

// ---------- 租户套餐 ----------

func packageQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableTenantPackage), model.TableTenantPackage)
}

// firstPackage 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstPackage(q *gorm.DB) (*model.TenantPackage, error) {
	return db.SelectOne[model.TenantPackage](q)
}

// GetTenantPackage TenantPackageServiceImpl#getTenantPackage。
func (s *Service) GetTenantPackage(ctx context.Context, tx *gorm.DB, id int64) (*model.TenantPackage, error) {
	if tx == nil {
		tx = s.db
	}
	return firstPackage(packageQuery(ctx, tx).Where("id = ?", id))
}

// ValidTenantPackage TenantPackageServiceImpl#validTenantPackage：存在且开启。在调用方事务里对套餐行加共享锁（FOR SHARE），
// 与套餐改菜单串行：创建租户、租户换套餐读到的是套餐改动提交后的菜单，或者套餐改动等这里提交后再按租户传播。
func (s *Service) ValidTenantPackage(ctx context.Context, tx *gorm.DB, id int64) (*model.TenantPackage, error) {
	found, err := firstPackage(packageQuery(ctx, tx).Where("id = ?", id).Clauses(clause.Locking{Strength: clause.LockingStrengthShare}))
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.TenantPackageNotExists)
	}
	if found.Status == commonenums.StatusDisable {
		return nil, exception.New(enums.TenantPackageDisable, found.Name)
	}
	return found, nil
}

// lockPackagesForUpdate 租户修改时的套餐锁：校验并共享锁新套餐（ValidTenantPackage）；套餐变化时原套餐也加共享锁，
// 两行按编号升序加锁。原套餐只用于互斥，不校验状态（允许从禁用的套餐迁出）：原套餐改菜单持有其写锁时，这里等它
// 传播完再按新套餐授权；这里先持锁时，原套餐改菜单等这里提交后按 package_id 重新枚举，已不包含本租户。
func (s *Service) lockPackagesForUpdate(ctx context.Context, tx *gorm.DB, oldID, newID int64) (*model.TenantPackage, error) {
	lockOld := func() error {
		var rows []model.TenantPackage
		return packageQuery(ctx, tx).Where("id = ?", oldID).Clauses(clause.Locking{Strength: clause.LockingStrengthShare}).
			Limit(1).Find(&rows).Error
	}
	if oldID < newID {
		if err := lockOld(); err != nil {
			return nil, err
		}
	}
	pkg, err := s.ValidTenantPackage(ctx, tx, newID)
	if err != nil {
		return nil, err
	}
	if oldID > newID {
		if err := lockOld(); err != nil {
			return nil, err
		}
	}
	return pkg, nil
}

// CreateTenantPackage TenantPackageServiceImpl#createTenantPackage。
func (s *Service) CreateTenantPackage(ctx context.Context, operator *int64, req *TenantPackageSaveReqVO) (int64, error) {
	if err := s.validatePackageNameUnique(ctx, s.db, nil, *req.Name); err != nil {
		return 0, err
	}
	// TenantPackageServiceImpl#createTenantPackage 用 BeanUtils.toBean 带上请求里的 id（db.AutoID）
	row := &model.TenantPackage{ID: db.AutoID(req.ID), Name: *req.Name, Status: int(*req.Status), Remark: req.Remark, MenuIDs: db.NormalizeNullable(req.MenuIDs)}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableTenantPackage, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateTenantPackage TenantPackageServiceImpl#updateTenantPackage：菜单（按 HashSet 遍历顺序逐个比较）变化时，同一事务里
// 调整使用该套餐的每个租户的角色菜单。
// 一致性（Go 增强，Java 默认隔离级别且不加锁）：READ_COMMITTED，先锁套餐行（FOR UPDATE）。并发的角色菜单分配、创建租户、
// 租户换套餐都先对套餐行加共享锁：它们先提交时这里等锁后读到其写入的授权、租户并按新菜单收回；这里先提交时它们读到新菜单。
func (s *Service) UpdateTenantPackage(ctx context.Context, operator *int64, req *TenantPackageSaveReqVO) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if req.ID == nil {
			return exception.New(enums.TenantPackageNotExists)
		}
		old, err := firstPackage(packageQuery(ctx, tx).Where("id = ?", *req.ID).Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate}))
		if err != nil {
			return err
		}
		if old == nil {
			return exception.New(enums.TenantPackageNotExists)
		}
		if err := s.validatePackageNameUnique(ctx, tx, req.ID, *req.Name); err != nil {
			return err
		}
		menuIDs := db.NormalizeNullable(req.MenuIDs)
		values := map[string]any{"name": *req.Name, "status": *req.Status, "menu_ids": menuIDs}
		db.SetIfNotNil(values, "remark", req.Remark)
		if _, err := db.Updates(packageQuery(ctx, tx).Where("id = ?", old.ID), values, operator); err != nil {
			return err
		}
		// CollUtil.isEqualList：库里为 null（含空白文本）与非 null 不相等；null 成员只与 null 成员相等
		if old.MenuIDs.Equal(menuIDs) {
			return nil
		}
		var tenants []model.Tenant
		if err := s.repo.query(ctx, tx).Where("package_id = ?", old.ID).Order("id").Find(&tenants).Error; err != nil {
			return err
		}
		for _, item := range tenants {
			if err := s.updateTenantRoleMenu(ctx, tx, operator, item.ID, menuIDs); err != nil {
				return err
			}
		}
		return nil
	}, db.ReadCommitted)
}

func (s *Service) countTenantsByPackage(ctx context.Context, gdb *gorm.DB, id int64) (int64, error) {
	var count int64
	err := s.repo.query(ctx, gdb).Where("package_id = ?", id).Count(&count).Error
	return count, err
}

// packageDeleteTimeout 套餐删除事务的时限：长于 MySQL innodb_lock_wait_timeout 默认的 50 秒（同 infra/job 的写库）。
const packageDeleteTimeout = 60 * time.Second

// packageDeleteContext 套餐删除不随请求取消（客户端断开后照常等锁、计数并提交或报使用中，结果写进访问日志，同 Java；
// test_infra_apilog.AccessLogTest.test_client_disconnect_logs_actual_result），只受 packageDeleteTimeout 约束。
func packageDeleteContext(ctx context.Context) (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.WithoutCancel(ctx), packageDeleteTimeout)
}

// lockPackagesForDelete 删除前按编号升序对套餐行加排他锁（FOR UPDATE），返回锁住的行（已删除、不存在的不在其中）。
func lockPackagesForDelete(ctx context.Context, tx *gorm.DB, ids []int64) ([]model.TenantPackage, error) {
	var rows []model.TenantPackage
	err := packageQuery(ctx, tx).Where("id IN ?", ids).Order("id").Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate}).
		Find(&rows).Error
	return rows, err
}

// DeleteTenantPackage TenantPackageServiceImpl#deleteTenantPackage。
// 一致性（Go 增强，Java 先计数后删除、不加锁）：READ_COMMITTED 事务里先锁套餐行（FOR UPDATE），再计数引用、逻辑删除。创建
// 租户、租户换套餐在各自事务里对套餐行加共享锁（ValidTenantPackage）：它们先提交时这里等锁后计数到新租户、报使用中；这里
// 先提交时它们读到套餐不存在。修订前计数不加锁，并发创建的租户未提交时计数为 0，删除等它提交后照常删除，留下引用已删除
// 套餐的租户（test_system_compat.PackageDeleteConsistencyTest）。
func (s *Service) DeleteTenantPackage(ctx context.Context, id int64, operator *int64) error {
	ctx, cancel := packageDeleteContext(ctx)
	defer cancel()
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		rows, err := lockPackagesForDelete(ctx, tx, []int64{id})
		if err != nil {
			return err
		}
		if len(rows) == 0 {
			return exception.New(enums.TenantPackageNotExists)
		}
		count, err := s.countTenantsByPackage(ctx, tx, id)
		if err != nil {
			return err
		}
		if count > 0 {
			return exception.New(enums.TenantPackageUsed)
		}
		_, err = db.MarkDeletedBy(packageQuery(ctx, tx).Where("id = ?", id), model.TableTenantPackage, operator)
		return err
	}, db.ReadCommitted)
}

// DeleteTenantPackageList TenantPackageServiceImpl#deleteTenantPackageList：不校验是否存在，按请求顺序逐个计数引用，
// 任一使用中时整体不删。锁与事务同 DeleteTenantPackage（全部套餐行按编号升序先加锁）。
func (s *Service) DeleteTenantPackageList(ctx context.Context, ids []int64, operator *int64) error {
	ctx, cancel := packageDeleteContext(ctx)
	defer cancel()
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if _, err := lockPackagesForDelete(ctx, tx, ids); err != nil {
			return err
		}
		for _, id := range ids {
			count, err := s.countTenantsByPackage(ctx, tx, id)
			if err != nil {
				return err
			}
			if count > 0 {
				return exception.New(enums.TenantPackageUsed)
			}
		}
		_, err := db.MarkDeletedBy(packageQuery(ctx, tx).Where("id IN ?", ids), model.TableTenantPackage, operator)
		return err
	}, db.ReadCommitted)
}

// validatePackageNameUnique TenantPackageServiceImpl#validateTenantPackageNameUnique；更新时传事务连接。
func (s *Service) validatePackageNameUnique(ctx context.Context, gdb *gorm.DB, id *int64, name string) error {
	if str.IsBlank(name) {
		return nil
	}
	found, err := firstPackage(packageQuery(ctx, gdb).Where("name = ?", name))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.TenantPackageNameDuplicate)
	}
	return nil
}

// GetTenantPackagePage TenantPackageMapper#selectPage。
func (s *Service) GetTenantPackagePage(ctx context.Context, req *TenantPackagePageReqVO) (web.PageResult[TenantPackageRespVO], error) {
	var rows []model.TenantPackage
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(packageQuery(ctx, s.db), "name", req.Name)
		q = db.EqIfPresent(q, "status", req.Status)
		q = db.LikeIfPresent(q, "remark", req.Remark)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[TenantPackageRespVO]{}, err
	}
	return web.MapPage(total, rows, PackageRespOf), nil
}

// GetTenantPackageListByStatus TenantPackageMapper#selectListByStatus。
func (s *Service) GetTenantPackageListByStatus(ctx context.Context, status int) ([]model.TenantPackage, error) {
	var rows []model.TenantPackage
	err := packageQuery(ctx, s.db).Where("status = ?", status).Order("id").Find(&rows).Error
	return rows, err
}
