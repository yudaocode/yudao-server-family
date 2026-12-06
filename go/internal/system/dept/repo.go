package dept

import (
	"context"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// system_dept 带 tenant_id，并受部门数据权限（id 列）约束：查询、计数、更新与删除都加两种条件。
type repo struct{}

func (repo) query(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope) *gorm.DB {
	q := db.NotDeleted(ts.Table(gdb.WithContext(ctx), model.TableDept), model.TableDept)
	return ds.Dept(q, model.TableDept)
}

func (r repo) selectByID(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id int64) (*model.Dept, error) {
	var rows []model.Dept
	if err := r.query(ctx, gdb, ts, ds).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

func (r repo) selectByIDs(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, ids []int64) ([]model.Dept, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	var rows []model.Dept
	err := r.query(ctx, gdb, ts, ds).Where("id IN ?", ids).Order("id").Find(&rows).Error
	return rows, err
}

// selectList DeptMapper#selectList(DeptListReqVO)：MyBatis 不排序，这里按主键取出后由 service 按 sort 稳定排序。
func (r repo) selectList(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, name *string, status *int32) ([]model.Dept, error) {
	var rows []model.Dept
	q := db.LikeIfPresent(r.query(ctx, gdb, ts, ds), "name", name)
	q = db.EqIfPresent(q, "status", status)
	err := q.Order("id").Find(&rows).Error
	return rows, err
}

// selectByParentIDAndName DeptMapper#selectByParentIdAndName（selectOne 多于一行时 Java 报错，这里取第一行）。
func (r repo) selectByParentIDAndName(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, parentID int64, name string) (*model.Dept, error) {
	var rows []model.Dept
	if err := r.query(ctx, gdb, ts, ds).Where("parent_id = ? AND name = ?", parentID, name).Order("id").Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

func (r repo) selectCountByParentID(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, parentID int64) (int64, error) {
	var count int64
	err := r.query(ctx, gdb, ts, ds).Where("parent_id = ?", parentID).Count(&count).Error
	return count, err
}

func (r repo) selectListByParentIDs(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, parentIDs []int64) ([]model.Dept, error) {
	if len(parentIDs) == 0 {
		return nil, nil
	}
	var rows []model.Dept
	err := r.query(ctx, gdb, ts, ds).Where("parent_id IN ?", parentIDs).Order("id").Find(&rows).Error
	return rows, err
}

func (repo) insert(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, row *model.Dept, operator *int64) error {
	tenantID, err := ts.InsertID()
	if err != nil {
		return err
	}
	row.TenantID = tenantID
	return db.InsertRow(gdb.WithContext(ctx), model.TableDept, row, operator)
}

func (r repo) updateByID(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, id int64, values map[string]any, operator *int64) error {
	_, err := db.Updates(r.query(ctx, gdb, ts, ds).Where("id = ?", id), values, operator)
	return err
}

func (r repo) deleteByIDs(ctx context.Context, gdb *gorm.DB, ts tenant.Scope, ds datapermission.Scope, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := db.MarkDeleted(r.query(ctx, gdb, ts, ds).Where("id IN ?", ids), model.TableDept)
	return err
}
