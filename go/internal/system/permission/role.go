package permission

import (
	"context"
	"sort"
	"strconv"
	"strings"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

func roleQuery(ctx context.Context, gdb *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TableRole), model.TableRole)
}

// firstRole 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstRole(q *gorm.DB) (*model.Role, error) {
	return db.SelectOne[model.Role](q)
}

// orDB tx 为 nil 时用连接池。
func (s *Service) orDB(tx *gorm.DB) *gorm.DB {
	if tx == nil {
		return s.db
	}
	return tx
}

// GetRole RoleServiceImpl#getRole（也作 getRoleFromCache，不缓存）。
func (s *Service) GetRole(ctx context.Context, tx *gorm.DB, ts tenant.Scope, id int64) (*model.Role, error) {
	return firstRole(roleQuery(ctx, s.orDB(tx), ts).Where("id = ?", id))
}

// CreateAdminRole RoleController#createRole → RoleServiceImpl#createRole（@Transactional）：独立事务创建自定义角色，提交后写
// 「创建角色」操作日志。
func (s *Service) CreateAdminRole(ctx context.Context, op operatelog.Request, ts tenant.Scope, req *RoleSaveReqVO) (int64, error) {
	var id int64
	var record operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var err error
		id, record, err = s.CreateRole(ctx, tx, ts, op.Operator(), req, nil)
		return err
	})
	if err != nil {
		return 0, err
	}
	s.dispatch(ctx, ts, op, record)
	return id, nil
}

// CreateRole RoleServiceImpl#createRole：在调用方事务里插入角色，返回编号与「创建角色」操作日志。
// roleType 为 nil 时为自定义角色；status 为 nil 时为开启；数据范围固定为全部。
func (s *Service) CreateRole(ctx context.Context, tx *gorm.DB, ts tenant.Scope, operator *int64, req *RoleSaveReqVO, roleType *int) (int64, operatelog.Record, error) {
	name, code := deref(req.Name), deref(req.Code)
	if err := s.validateRoleDuplicate(ctx, tx, ts, name, code, nil); err != nil {
		return 0, operatelog.Record{}, err
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return 0, operatelog.Record{}, err
	}
	// RoleServiceImpl#createRole 用 BeanUtils.toBean 带上请求里的 id（db.AutoID）
	row := &model.Role{
		ID:   db.AutoID(req.ID),
		Name: name, Code: code, Sort: int(derefInt32(req.Sort)), Status: commonenums.StatusEnable, Type: enums.RoleTypeCustom,
		Remark: req.Remark, DataScope: enums.DataScopeAll, TenantID: tenantID,
	}
	if roleType != nil {
		row.Type = *roleType
	}
	if req.Status != nil {
		row.Status = int(*req.Status)
	}
	if err := db.InsertRow(tx.WithContext(ctx), model.TableRole, row, operator); err != nil {
		return 0, operatelog.Record{}, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, operatelog.Record{}, err
	}
	return row.ID, operatelog.Record{
		Type: enums.LogRoleType, SubType: enums.LogRoleCreateSubType, BizID: row.ID,
		Action: "创建了角色【" + row.Name + "】",
	}, nil
}

// UpdateRole RoleServiceImpl#updateRole：只写非 null 的字段；操作日志的角色名取修改前的值，差异按 RoleSaveReqVO 的
// @DiffLogField 字段比较修改前的角色与请求。
func (s *Service) UpdateRole(ctx context.Context, op operatelog.Request, ts tenant.Scope, req *RoleSaveReqVO) error {
	var record operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		old, err := s.validateRoleForUpdate(ctx, tx, ts, req.ID)
		if err != nil {
			return err
		}
		if err := s.validateRoleDuplicate(ctx, tx, ts, deref(req.Name), deref(req.Code), req.ID); err != nil {
			return err
		}
		values := map[string]any{}
		db.SetIfNotNil(values, "name", req.Name)
		db.SetIfNotNil(values, "code", req.Code)
		db.SetIfNotNil(values, "sort", req.Sort)
		db.SetIfNotNil(values, "status", req.Status)
		db.SetIfNotNil(values, "remark", req.Remark)
		if _, err := db.Updates(roleQuery(ctx, tx, ts).Where("id = ?", old.ID), values, op.Operator()); err != nil {
			return err
		}
		diff := (&operatelog.Diff{}).
			Scalar("name", "角色名称", &old.Name, req.Name).
			Scalar("code", "角色标志", &old.Code, req.Code).
			Scalar("sort", "显示顺序", intText(old.Sort), int32Text(req.Sort)).
			Scalar("status", "状态", intText(old.Status), int32Text(req.Status)).
			Scalar("remark", "备注", old.Remark, req.Remark)
		record = operatelog.Record{
			Type: enums.LogRoleType, SubType: enums.LogRoleUpdateSubType, BizID: old.ID,
			Action: "更新了角色【" + old.Name + "】: " + diff.String(),
		}
		return nil
	})
	if err != nil {
		return err
	}
	s.dispatch(ctx, ts, op, record)
	return nil
}

// UpdateRoleDataScope RoleServiceImpl#updateRoleDataScope：deptIDs 为 nil（JSON 显式 null）时不改该列。
func (s *Service) UpdateRoleDataScope(ctx context.Context, operator *int64, ts tenant.Scope, id int64, dataScope int32, deptIDs []*int64) error {
	if _, err := s.validateRoleForUpdate(ctx, s.db, ts, &id); err != nil {
		return err
	}
	values := map[string]any{"data_scope": dataScope}
	if deptIDs != nil {
		// null 成员原样保存（JacksonTypeHandler），之后按这个角色算数据权限时才失败
		values["data_scope_dept_ids"] = db.NormalizeNullable(deptIDs)
	}
	_, err := db.Updates(roleQuery(ctx, s.db, ts).Where("id = ?", id), values, operator)
	return err
}

// DeleteRole RoleServiceImpl#deleteRole：同一事务里删除角色及其用户、菜单授权，提交后写「删除角色」操作日志。
func (s *Service) DeleteRole(ctx context.Context, op operatelog.Request, ts tenant.Scope, id int64) error {
	var record operatelog.Record
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		role, err := s.validateRoleForUpdate(ctx, tx, ts, &id)
		if err != nil {
			return err
		}
		if _, err := db.MarkDeletedBy(roleQuery(ctx, tx, ts).Where("id = ?", id), model.TableRole, op.Operator()); err != nil {
			return err
		}
		if err := s.processRoleDeleted(ctx, tx, ts, id); err != nil {
			return err
		}
		record = operatelog.Record{
			Type: enums.LogRoleType, SubType: enums.LogRoleDeleteSubType, BizID: id,
			Action: "删除了角色【" + role.Name + "】",
		}
		return nil
	})
	if err != nil {
		return err
	}
	s.dispatch(ctx, ts, op, record)
	return nil
}

// DeleteRoleList RoleServiceImpl#deleteRoleList：没有操作日志。
//
// ids 含 null 成员时，Java 按顺序校验到 null 报「角色不存在」（selectById(null) 为 null），之前的成员照常校验。
func (s *Service) DeleteRoleList(ctx context.Context, operator *int64, ts tenant.Scope, list web.LongList) error {
	ids := list.Values
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		for _, id := range list.BeforeNull() {
			if _, err := s.validateRoleForUpdate(ctx, tx, ts, &id); err != nil {
				return err
			}
		}
		if list.HasNull() {
			return exception.New(enums.RoleNotExists)
		}
		if _, err := db.MarkDeletedBy(roleQuery(ctx, tx, ts).Where("id IN ?", ids), model.TableRole, operator); err != nil {
			return err
		}
		for _, id := range ids {
			if err := s.processRoleDeleted(ctx, tx, ts, id); err != nil {
				return err
			}
		}
		return nil
	})
}

// validateRoleDuplicate RoleServiceImpl#validateRoleDuplicate。
func (s *Service) validateRoleDuplicate(ctx context.Context, tx *gorm.DB, ts tenant.Scope, name, code string, id *int64) error {
	if code == enums.RoleCodeSuperAdmin {
		return exception.New(enums.RoleAdminCodeError, code)
	}
	found, err := firstRole(roleQuery(ctx, s.orDB(tx), ts).Where("name = ?", name))
	if err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.RoleNameDuplicate, name)
	}
	if strings.TrimSpace(code) == "" {
		return nil
	}
	if found, err = firstRole(roleQuery(ctx, s.orDB(tx), ts).Where("code = ?", code)); err != nil {
		return err
	}
	if found != nil && (id == nil || found.ID != *id) {
		return exception.New(enums.RoleCodeDuplicate, code)
	}
	return nil
}

// validateRoleForUpdate RoleServiceImpl#validateRoleForUpdate：存在且不是系统内置角色。
func (s *Service) validateRoleForUpdate(ctx context.Context, tx *gorm.DB, ts tenant.Scope, id *int64) (*model.Role, error) {
	if id == nil {
		return nil, exception.New(enums.RoleNotExists)
	}
	role, err := s.GetRole(ctx, tx, ts, *id)
	if err != nil {
		return nil, err
	}
	if role == nil {
		return nil, exception.New(enums.RoleNotExists)
	}
	if role.Type == enums.RoleTypeSystem {
		return nil, exception.New(enums.RoleCanNotUpdateSystemTypeRole)
	}
	return role, nil
}

// GetRolePage RoleMapper#selectPage：按 sort 升序。
func (s *Service) GetRolePage(ctx context.Context, ts tenant.Scope, req *RolePageReqVO) (web.PageResult[RoleRespVO], error) {
	var rows []model.Role
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(roleQuery(ctx, s.db, ts), "name", req.Name)
		q = db.LikeIfPresent(q, "code", req.Code)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "sort ASC, id ASC", req.Page, &rows)
	if err != nil {
		return web.PageResult[RoleRespVO]{}, err
	}
	return web.MapPage(total, rows, RoleRespOf), nil
}

// GetSimpleRoleList 开启的角色，按 sort 稳定排序（RoleController#getSimpleRoleList）。
func (s *Service) GetSimpleRoleList(ctx context.Context, ts tenant.Scope) ([]model.Role, error) {
	var rows []model.Role
	err := roleQuery(ctx, s.db, ts).Where("status IN ?", []int{commonenums.StatusEnable}).Order("id").Find(&rows).Error
	sort.SliceStable(rows, func(i, j int) bool { return rows[i].Sort < rows[j].Sort })
	return rows, err
}

// GetAllRoles RoleServiceImpl#getRoleList()：租户内全部角色。
func (s *Service) GetAllRoles(ctx context.Context, tx *gorm.DB, ts tenant.Scope) ([]model.Role, error) {
	var rows []model.Role
	err := roleQuery(ctx, s.orDB(tx), ts).Order("id").Find(&rows).Error
	return rows, err
}

// ValidateRoleList RoleServiceImpl#validateRoleList：每个角色存在且开启。
func (s *Service) ValidateRoleList(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	roles, err := s.repo.selectRolesByIDs(ctx, s.orDB(tx), ts, ids)
	if err != nil {
		return err
	}
	byID := make(map[int64]model.Role, len(roles))
	for _, role := range roles {
		byID[role.ID] = role
	}
	for _, id := range ids {
		role, ok := byID[id]
		if !ok {
			return exception.New(enums.RoleNotExists)
		}
		if role.Status != commonenums.StatusEnable {
			return exception.New(enums.RoleIsDisable, role.Name)
		}
	}
	return nil
}

func (s *Service) dispatch(ctx context.Context, ts tenant.Scope, op operatelog.Request, records ...operatelog.Record) {
	if tenantID, ok := ts.ID(); ok {
		operatelog.Dispatch(ctx, s.logs, tenantID, op, records...)
	}
}

func deref(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}

func derefInt32(value *int32) int32 {
	if value == nil {
		return 0
	}
	return *value
}

func intText(value int) *string {
	text := strconv.Itoa(value)
	return &text
}

func int32Text(value *int32) *string {
	if value == nil {
		return nil
	}
	text := strconv.Itoa(int(*value))
	return &text
}
