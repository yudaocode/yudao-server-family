// Package user 管理员用户，对应 Java AdminUserServiceImpl。本阶段只有登录纵切用到的查询与更新。
package user

import (
	"context"
	"time"

	"golang.org/x/crypto/bcrypt"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// Service 用户服务。
type Service struct {
	db   *gorm.DB
	repo repo
}

// NewService 构造用户服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// GetUserByUsername AdminUserServiceImpl#getUserByUsername。
func (s *Service) GetUserByUsername(ctx context.Context, scope tenant.Scope, username string) (*model.AdminUser, error) {
	return s.repo.selectByUsername(ctx, s.db, scope, username)
}

// GetUser AdminUserServiceImpl#getUser；tx 为 nil 时用连接池。
func (s *Service) GetUser(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	if tx == nil {
		tx = s.db
	}
	return s.repo.selectByID(ctx, tx, scope, id)
}

// LockForToken 在调用方事务里锁住用户行，返回未删除的用户；用户不存在时为 nil。
func (s *Service) LockForToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64) (*model.AdminUser, error) {
	return s.repo.lockForToken(ctx, tx, scope, id)
}

// UpdateUserLogin AdminUserServiceImpl#updateUserLogin。
func (s *Service) UpdateUserLogin(ctx context.Context, scope tenant.Scope, id int64, ip string) error {
	return s.repo.updateLogin(ctx, s.db, scope, id, ip, time.Now())
}

// IsPasswordMatch Spring BCryptPasswordEncoder#matches：哈希为空或格式不合法时返回 false。
func (s *Service) IsPasswordMatch(raw, encoded string) bool {
	if encoded == "" {
		return false
	}
	return bcrypt.CompareHashAndPassword([]byte(encoded), []byte(raw)) == nil
}
