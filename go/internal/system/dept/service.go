// Package dept 部门，对应 Java DeptController、DeptServiceImpl。
//
// 与 Java 的差异：不实现 `dept_children_ids` 缓存（Java 用 Redis 缓存子部门编号，增删改时整体失效），每次查库。
package dept

import (
	"context"
	"slices"
	"sort"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// maxDepth Java 遍历父子部门时的上限 Short.MAX_VALUE。
const maxDepth = 32767

// Service 部门服务。
type Service struct {
	db   *gorm.DB
	repo repo
}

// NewService 构造部门服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// CreateDept DeptServiceImpl#createDept。
func (s *Service) CreateDept(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, operator *int64, req *DeptSaveReqVO) (int64, error) {
	parentID := req.parentID()
	if err := s.validateParentDept(ctx, ts, ds, nil, parentID); err != nil {
		return 0, err
	}
	if err := s.validateDeptNameUnique(ctx, ts, ds, nil, parentID, *req.Name); err != nil {
		return 0, err
	}
	row := &model.Dept{
		ID: db.AutoID(req.ID), Name: *req.Name, ParentID: parentID, Sort: int(*req.Sort), LeaderUserID: req.LeaderUserID,
		Phone: req.Phone, Email: req.Email, Status: int(*req.Status),
	}
	if err := s.repo.insert(ctx, s.db, ts, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateDept DeptServiceImpl#updateDept：只写非 null 的字段（updateById）。
func (s *Service) UpdateDept(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, operator *int64, req *DeptSaveReqVO) error {
	parentID := req.parentID()
	if err := s.validateDeptExists(ctx, ts, ds, req.ID); err != nil {
		return err
	}
	if err := s.validateParentDept(ctx, ts, ds, req.ID, parentID); err != nil {
		return err
	}
	if err := s.validateDeptNameUnique(ctx, ts, ds, req.ID, parentID, *req.Name); err != nil {
		return err
	}
	if req.ID == nil {
		// Java updateById 的 id 为 null 时 MyBatis-Plus 不更新任何行
		return nil
	}
	values := map[string]any{"name": *req.Name, "parent_id": parentID, "sort": *req.Sort, "status": *req.Status}
	db.SetIfNotNil(values, "leader_user_id", req.LeaderUserID)
	db.SetIfNotNil(values, "phone", req.Phone)
	db.SetIfNotNil(values, "email", req.Email)
	return s.repo.updateByID(ctx, s.db, ts, ds, *req.ID, values, operator)
}

// DeleteDept DeptServiceImpl#deleteDept。
func (s *Service) DeleteDept(ctx context.Context, operator *int64, ts tenant.Scope, ds datapermission.Scope, id int64) error {
	if err := s.validateDeptExists(ctx, ts, ds, &id); err != nil {
		return err
	}
	count, err := s.repo.selectCountByParentID(ctx, s.db, ts, ds, id)
	if err != nil {
		return err
	}
	if count > 0 {
		return exception.New(enums.DeptExitsChildren)
	}
	return s.repo.deleteByIDs(ctx, s.db, ts, ds, []int64{id}, operator)
}

// DeleteDeptList DeptServiceImpl#deleteDeptList：先按顺序校验每个部门在数据权限范围内（跨租户访问与关闭数据权限时跳过；
// null 成员只在全部数据权限时通过，否则报「部门(null)不在…」），再逐个检查子部门（null 按 parent_id = NULL 计数为 0），
// 删除时 null 成员匹配不到行。
func (s *Service) DeleteDeptList(ctx context.Context, operator *int64, ts tenant.Scope, ds datapermission.Scope, list web.LongList) error {
	for _, id := range list.BeforeNull() {
		if !ds.AllowsDept(id) {
			return exception.New(enums.DeptNotInScope, id)
		}
	}
	if list.HasNull() && !ds.AllowsNullDept() {
		return exception.New(enums.DeptNotInScope, "null")
	}
	ids := list.Values
	for _, id := range ids[len(list.BeforeNull()):] {
		if !ds.AllowsDept(id) {
			return exception.New(enums.DeptNotInScope, id)
		}
	}
	for _, id := range ids {
		count, err := s.repo.selectCountByParentID(ctx, s.db, ts, ds, id)
		if err != nil {
			return err
		}
		if count > 0 {
			return exception.New(enums.DeptExitsChildren)
		}
	}
	return s.repo.deleteByIDs(ctx, s.db, ts, ds, ids, operator)
}

func (s *Service) validateDeptExists(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, id *int64) error {
	if id == nil {
		return nil
	}
	found, err := s.repo.selectByID(ctx, s.db, ts, ds, *id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.DeptNotFound)
	}
	return nil
}

// validateParentDept DeptServiceImpl#validateParentDept：父部门存在，且不能是自己或自己的子部门。
func (s *Service) validateParentDept(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, id *int64, parentID int64) error {
	if parentID == model.DeptParentIDRoot {
		return nil
	}
	if id != nil && *id == parentID {
		return exception.New(enums.DeptParentError)
	}
	parent, err := s.repo.selectByID(ctx, s.db, ts, ds, parentID)
	if err != nil {
		return err
	}
	if parent == nil {
		return exception.New(enums.DeptParentNotExits)
	}
	if id == nil {
		return nil
	}
	for i := 0; i < maxDepth; i++ {
		parentID = parent.ParentID
		if parentID == *id {
			return exception.New(enums.DeptParentIsChild)
		}
		if parentID == model.DeptParentIDRoot {
			break
		}
		if parent, err = s.repo.selectByID(ctx, s.db, ts, ds, parentID); err != nil {
			return err
		}
		if parent == nil {
			break
		}
	}
	return nil
}

func (s *Service) validateDeptNameUnique(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, id *int64, parentID int64, name string) error {
	found, err := s.repo.selectByParentIDAndName(ctx, s.db, ts, ds, parentID, name)
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.DeptNameDuplicate)
	}
	return nil
}

// GetDept DeptServiceImpl#getDept。
func (s *Service) GetDept(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, id int64) (*model.Dept, error) {
	return s.repo.selectByID(ctx, s.db, ts, ds, id)
}

// GetDeptList DeptServiceImpl#getDeptList(reqVO)：按 sort 稳定排序。
func (s *Service) GetDeptList(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, name *string, status *int32) ([]model.Dept, error) {
	rows, err := s.repo.selectList(ctx, s.db, ts, ds, name, status)
	sort.SliceStable(rows, func(i, j int) bool { return rows[i].Sort < rows[j].Sort })
	return rows, err
}

// GetDeptMap DeptService#getDeptMap。
func (s *Service) GetDeptMap(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, ids []int64) (map[int64]model.Dept, error) {
	if tx == nil {
		tx = s.db
	}
	rows, err := s.repo.selectByIDs(ctx, tx, ts, ds, distinct(ids))
	result := make(map[int64]model.Dept, len(rows))
	for _, row := range rows {
		result[row.ID] = row
	}
	return result, err
}

// GetChildDeptList DeptServiceImpl#getChildDeptList：逐层取子部门。
func (s *Service) GetChildDeptList(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, ids []int64) ([]model.Dept, error) {
	var children []model.Dept
	parentIDs := ids
	for i := 0; i < maxDepth; i++ {
		rows, err := s.repo.selectListByParentIDs(ctx, s.db, ts, ds, parentIDs)
		if err != nil {
			return nil, err
		}
		if len(rows) == 0 {
			break
		}
		children = append(children, rows...)
		parentIDs = parentIDs[:0:0]
		for _, row := range rows {
			parentIDs = append(parentIDs, row.ID)
		}
	}
	return children, nil
}

// GetChildDeptIDListFromCache DeptServiceImpl#getChildDeptIdListFromCache（@DataPermission(enable = false)），不缓存。
func (s *Service) GetChildDeptIDListFromCache(ctx context.Context, ts tenant.Scope, id int64) ([]int64, error) {
	children, err := s.GetChildDeptList(ctx, ts, datapermission.Ignore("DeptServiceImpl#getChildDeptIdListFromCache @DataPermission(enable = false)"), []int64{id})
	ids := make([]int64, 0, len(children))
	for _, child := range children {
		ids = append(ids, child.ID)
	}
	return ids, err
}

// ValidateDeptList DeptServiceImpl#validateDeptList：每个部门存在且开启。
func (s *Service) ValidateDeptList(ctx context.Context, tx *gorm.DB, ts tenant.Scope, ds datapermission.Scope, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	depts, err := s.GetDeptMap(ctx, tx, ts, ds, ids)
	if err != nil {
		return err
	}
	for _, id := range ids {
		found, ok := depts[id]
		if !ok {
			return exception.New(enums.DeptNotFound)
		}
		if found.Status != commonenums.StatusEnable {
			return exception.New(enums.DeptNotEnable, found.Name)
		}
	}
	return nil
}

func distinct(ids []int64) []int64 {
	result := slices.Clone(ids)
	slices.Sort(result)
	return slices.Compact(result)
}
