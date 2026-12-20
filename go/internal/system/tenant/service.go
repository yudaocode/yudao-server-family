// Package tenant 租户与租户套餐：登录前的租户查询、框架的租户校验与管理接口，对应 Java TenantController、
// TenantPackageController、TenantServiceImpl、TenantPackageServiceImpl。
//
// system_tenant、system_tenant_package 是 @TenantIgnore 的表。与 Java 的差异：Java 的 TenantFrameworkServiceImpl
// 缓存租户校验结果 1 分钟，这里每次查库。
package tenant

import (
	"context"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 租户服务。
type Service struct {
	db   *gorm.DB
	repo repo
	deps Deps
}

// NewService 构造租户服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// GetTenantByName TenantServiceImpl#getTenantByName：只看未删除的租户，不看状态与过期时间。
func (s *Service) GetTenantByName(ctx context.Context, name string) (*model.Tenant, error) {
	rows, err := s.repo.selectByName(ctx, s.db, name)
	if err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("租户名 %q 对应多条记录", name)
	}
}

// GetTenantListByStatus TenantServiceImpl#getTenantListByStatus。
func (s *Service) GetTenantListByStatus(ctx context.Context, status int) ([]model.Tenant, error) {
	return s.repo.selectListByStatus(ctx, s.db, status)
}

// GetTenantByWebsite TenantServiceImpl#getTenantByWebsite：取第一个匹配的租户。
func (s *Service) GetTenantByWebsite(ctx context.Context, website string) (*model.Tenant, error) {
	rows, err := s.repo.selectListByWebsite(ctx, s.db, website)
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// ValidTenant TenantServiceImpl#validTenant：存在、未禁用、未过期。
// 与 Java 的差异：Java 经 TenantFrameworkServiceImpl 缓存校验结果 1 分钟，这里每次查库，状态变更立即生效。
func (s *Service) ValidTenant(ctx context.Context, id int64) error {
	tenant, err := s.repo.selectByID(ctx, s.db, id)
	if err != nil {
		return err
	}
	if tenant == nil {
		return exception.New(enums.TenantNotExists)
	}
	if tenant.Status == commonenums.StatusDisable {
		return exception.New(enums.TenantDisable, tenant.Name)
	}
	if time.Now().After(tenant.ExpireTime) {
		return exception.New(enums.TenantExpire, tenant.Name)
	}
	return nil
}

// isBlank Hutool StrUtil.isBlank。
func isBlank(value string) bool {
	return strings.TrimSpace(value) == ""
}
