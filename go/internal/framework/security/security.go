// Package security 定义登录用户与认证、授权、租户校验的业务接口，对应 Java yudao-spring-boot-starter-security
// 的 LoginUser、OAuth2TokenCommonApi、PermissionCommonApi 与 TenantFrameworkService。
//
// framework 不实现业务：这些接口由 system 实现，app 注入。Gin 中间件在 framework/web。
package security

import (
	"context"
	"strings"
	"time"

	"yudao-server-family/go/internal/framework/datapermission"
)

const (
	// TokenHeader 认证令牌请求头，值为 `Bearer {token}`（yudao.security.token-header）。
	TokenHeader = "Authorization"
	// TokenParameter 认证令牌查询参数，用于无法带请求头的场景（yudao.security.token-parameter）。
	TokenParameter = "token"
	// TenantIDHeader 租户编号请求头。
	TenantIDHeader = "tenant-id"
	// VisitTenantIDHeader 访问（切换）的租户编号请求头。
	VisitTenantIDHeader = "visit-tenant-id"
	// VisitTenantPermission 切换租户需要的权限（TenantVisitContextInterceptor）。
	VisitTenantPermission = "system:tenant:visit"
)

// 用户类型，对应 Java UserTypeEnum。
const (
	UserTypeMember = 1
	UserTypeAdmin  = 2
)

// LoginUser 登录用户，对应 Java LoginUser。
type LoginUser struct {
	ID          int64
	UserType    int
	TenantID    int64
	Scopes      []string
	ExpiresTime time.Time
	// Info 访问令牌里的用户信息（nickname、deptId）。
	Info map[string]string
	// VisitTenantID 切换后的访问租户（visit-tenant-id），未切换时为 nil。
	VisitTenantID *int64
}

// IsVisiting 是否正在访问其它租户。
func (u *LoginUser) IsVisiting() bool {
	return u.VisitTenantID != nil && *u.VisitTenantID != u.TenantID
}

// Backend 由 system 实现的认证与授权能力。
type Backend interface {
	// CheckAccessToken 校验访问令牌。令牌不存在或过期时返回 *exception.ServiceError，调用方按匿名处理；
	// 其它错误（数据库故障）按系统异常拒绝请求。
	CheckAccessToken(ctx context.Context, token string) (*LoginUser, error)
	// HasAnyPermissions 用户在租户内是否拥有任一权限（PermissionService#hasAnyPermissions）。
	HasAnyPermissions(ctx context.Context, user *LoginUser, tenantID int64, permissions ...string) (bool, error)
	// ValidTenant 校验租户存在、启用且未过期（TenantFrameworkService#validTenant）。
	ValidTenant(ctx context.Context, tenantID int64) error
	// GetDeptDataPermission 用户在租户内的部门数据权限（PermissionServiceImpl#getDeptDataPermission）。
	GetDeptDataPermission(ctx context.Context, tenantID, userID int64) (datapermission.DeptDataPermission, error)
}

// ObtainAuthorization 对应 Java SecurityFrameworkUtils#obtainAuthorization：先取请求头，为空再取参数；
// 没有可见字符时返回空串；含 `Bearer ` 时取其后的部分并去掉首尾空白，否则原样返回。
func ObtainAuthorization(header, parameter string) string {
	token := header
	if token == "" {
		token = parameter
	}
	if strings.TrimSpace(token) == "" {
		return ""
	}
	if index := strings.Index(token, "Bearer "); index >= 0 {
		return strings.TrimSpace(token[index+7:])
	}
	return token
}
