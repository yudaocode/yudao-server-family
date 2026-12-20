package user

import (
	"context"
	"fmt"
	"strconv"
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

// selectByUsername AdminUserMapper#selectByUsername（MyBatis-Plus selectOne）：多于一行未删除的同名用户时
// 返回错误（Java TooManyResultsException，按系统异常处理）。
func (r repo) selectByUsername(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, username string) (*model.AdminUser, error) {
	var rows []model.AdminUser
	if err := r.query(ctx, gdb, scope).Where("username = ?", username).Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("租户 %s 下有多个未删除的用户名 %q", scope.String(), username)
	}
}

// selectByID AdminUserMapper#selectById。
func (r repo) selectByID(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	return first(r.query(ctx, gdb, scope).Where("id = ?", id))
}

// lockForToken 签发令牌前在事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。
func (r repo) lockForToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	return first(r.query(ctx, tx, scope).Where("id = ?", id).Clauses(clause.Locking{Strength: clause.LockingStrengthShare}))
}

// updateLogin AdminUserServiceImpl#updateUserLogin（updateById）：显式写 login_ip、login_date、update_time；
// updater 是填充列，无条件出现在 SET 里：请求带有效登录令牌时写该用户，匿名写 SQL NULL（Java 9be291b8 双库实跑）。
func (r repo) updateLogin(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, id int64, ip string, operator *int64, now time.Time) error {
	values := map[string]any{"login_ip": ip, "login_date": now, "update_time": now, "updater": nil}
	if operator != nil {
		values["updater"] = strconv.FormatInt(*operator, 10)
	}
	return r.query(ctx, gdb, scope).Where("id = ?", id).Updates(values).Error
}
