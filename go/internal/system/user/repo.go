package user

import (
	"context"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

type repo struct{}

func (repo) query(ctx context.Context, gdb *gorm.DB, scope tenant.Scope) *gorm.DB {
	return db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableUsers), model.TableUsers)
}

func first(query *gorm.DB) (*model.AdminUser, error) {
	var rows []model.AdminUser
	if err := query.Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// selectByUsername AdminUserMapper#selectByUsername。
func (r repo) selectByUsername(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, username string) (*model.AdminUser, error) {
	return first(r.query(ctx, gdb, scope).Where("username = ?", username).Order("id"))
}

// selectByID AdminUserMapper#selectById。
func (r repo) selectByID(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	return first(r.query(ctx, gdb, scope).Where("id = ?", id))
}

// lockForToken 签发令牌前在事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。
func (r repo) lockForToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	return first(r.query(ctx, tx, scope).Where("id = ?", id).Clauses(clause.Locking{Strength: clause.LockingStrengthShare}))
}

// updateLogin AdminUserServiceImpl#updateUserLogin：显式写 login_ip、login_date、update_time。
func (r repo) updateLogin(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, id int64, ip string, now time.Time) error {
	return r.query(ctx, gdb, scope).Where("id = ?", id).
		Updates(map[string]any{"login_ip": ip, "login_date": now, "update_time": now}).Error
}
