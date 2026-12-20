// Package security system 对 framework 的安全适配：用令牌、权限、租户的 service 实现 framework/security.Backend
// （认证、授权、租户校验与部门数据权限），由 app 注入 framework。
package security

import (
	"context"

	"yudao-server-family/go/internal/framework/datapermission"
	fwsecurity "yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/oauth2/token"
	"yudao-server-family/go/internal/system/permission"
	tenantapi "yudao-server-family/go/internal/system/tenant"
)

// Backend framework 需要的认证、授权与租户校验能力。
type Backend struct {
	tokens      *token.Service
	permissions *permission.Service
	tenants     *tenantapi.Service
}

var _ fwsecurity.Backend = (*Backend)(nil)

// NewBackend 用 system 的令牌、权限与租户 service 构造安全适配。
func NewBackend(tokens *token.Service, permissions *permission.Service, tenants *tenantapi.Service) *Backend {
	return &Backend{tokens: tokens, permissions: permissions, tenants: tenants}
}

// CheckAccessToken 校验访问令牌，返回登录用户。
func (b *Backend) CheckAccessToken(ctx context.Context, accessToken string) (*fwsecurity.LoginUser, error) {
	return b.tokens.CheckAccessToken(ctx, accessToken)
}

// HasAnyPermissions 角色与授权都在给定租户内判定（守卫传入当前租户；越权访问其它租户的请求已被拦截）。
func (b *Backend) HasAnyPermissions(ctx context.Context, user *fwsecurity.LoginUser, tenantID int64, permissions ...string) (bool, error) {
	return b.permissions.HasAnyPermissions(ctx, tenant.Of(tenantID), user.ID, permissions...)
}

// ValidTenant 校验租户存在、未停用、未过期。
func (b *Backend) ValidTenant(ctx context.Context, tenantID int64) error {
	return b.tenants.ValidTenant(ctx, tenantID)
}

// GetDeptDataPermission 用户在给定租户内的部门数据权限（PermissionServiceImpl#getDeptDataPermission）。
func (b *Backend) GetDeptDataPermission(ctx context.Context, tenantID, userID int64) (datapermission.DeptDataPermission, error) {
	return b.permissions.GetDeptDataPermission(ctx, tenant.Of(tenantID), userID)
}
