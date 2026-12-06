// Package user 管理员用户，对应 Java AdminUserServiceImpl、UserController、UserProfileController。
//
// system_users 带 tenant_id，并受部门数据权限约束（dept_id、id 列）。登录、令牌签发用到的查询在没有登录用户的上下文里
// 执行（Java 数据权限规则不生效），所以 GetUserByUsername、GetUser、LockForToken 只按租户过滤；管理接口用 admin.go 里
// 带 datapermission.Scope 的方法。
package user

import (
	"context"
	"fmt"
	"time"
	"unicode/utf8"

	"golang.org/x/crypto/bcrypt"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// Service 用户服务。
type Service struct {
	db     *gorm.DB
	repo   repo
	deps   Deps
	tokens TokenRemover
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

// GetUserByMobile AdminUserServiceImpl#getUserByMobile（AdminUserMapper#selectByMobile 为 selectOne：多于一行未删除的
// 同手机号用户时报错，按系统异常处理）；tx 为 nil 时用连接池。
func (s *Service) GetUserByMobile(ctx context.Context, tx *gorm.DB, scope tenant.Scope, mobile string) (*model.AdminUser, error) {
	if tx == nil {
		tx = s.db
	}
	var rows []model.AdminUser
	if err := s.repo.query(ctx, tx, scope).Where("mobile = ?", mobile).Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("租户 %s 下有多个未删除的手机号 %q", scope.String(), mobile)
	}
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
