package tenant

import (
	"context"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/system/model"
)

// system_tenant 是 Java @TenantIgnore 的 TenantDO，没有 tenant_id 列，查询不加租户条件。
type repo struct{}

func (repo) query(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableTenant), model.TableTenant)
}

// selectByName TenantMapper#selectByName（selectOne：多于一行时 MyBatis-Plus 报错，这里同样报错）。
func (r repo) selectByName(ctx context.Context, gdb *gorm.DB, name string) ([]model.Tenant, error) {
	var rows []model.Tenant
	err := r.query(ctx, gdb).Where("name = ?", name).Order("id").Limit(2).Find(&rows).Error
	return rows, err
}

// selectByID TenantMapper#selectById。
func (r repo) selectByID(ctx context.Context, gdb *gorm.DB, id int64) (*model.Tenant, error) {
	var rows []model.Tenant
	if err := r.query(ctx, gdb).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// selectListByStatus TenantMapper#selectListByStatus。
func (r repo) selectListByStatus(ctx context.Context, gdb *gorm.DB, status int) ([]model.Tenant, error) {
	var rows []model.Tenant
	err := r.query(ctx, gdb).Where("status = ?", status).Order("id").Find(&rows).Error
	return rows, err
}

// selectListByWebsite TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites")（db.FindInSet）。
func (r repo) selectListByWebsite(ctx context.Context, gdb *gorm.DB, website string) ([]model.Tenant, error) {
	var rows []model.Tenant
	err := r.query(ctx, gdb).Where(db.FindInSet(gdb, "websites"), website).Order("id").Find(&rows).Error
	return rows, err
}
