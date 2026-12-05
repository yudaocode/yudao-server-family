// Package user 管理员用户，对应 Java AdminUserServiceImpl。本阶段只有登录纵切用到的查询与更新。
package user

import (
	"context"
	"time"
	"unicode/utf8"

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

// UpdateUserLogin AdminUserServiceImpl#updateUserLogin。operator 为当前请求的登录用户（写 updater），匿名时为 nil。
// login_ip 按列宽 50 个字符截断（Java 遇到超长的代理头在 MySQL 严格模式下写库失败，见 go/AGENTS.md「与 Java 的差异」）。
func (s *Service) UpdateUserLogin(ctx context.Context, scope tenant.Scope, id int64, ip string, operator *int64) error {
	if utf8.RuneCountInString(ip) > loginIPWidth {
		ip = string([]rune(ip)[:loginIPWidth])
	}
	return s.repo.updateLogin(ctx, s.db, scope, id, ip, operator, time.Now())
}

// loginIPWidth system_users.login_ip 的列宽。
const loginIPWidth = 50

// IsPasswordMatch Spring BCryptPasswordEncoder#matches：哈希为空或格式不合法时返回 false。
func (s *Service) IsPasswordMatch(raw, encoded string) bool {
	if encoded == "" {
		return false
	}
	return bcrypt.CompareHashAndPassword([]byte(encoded), []byte(raw)) == nil
}
