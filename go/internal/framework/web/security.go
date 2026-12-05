package web

import (
	"errors"
	"log/slog"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/tenant"
)

const (
	loginUserKey     = "yudao.loginUser"
	tenantContextKey = "yudao.tenantContext"
	backendKey       = "yudao.securityBackend"
)

var (
	tenantForbidden = exception.Of(exception.Forbidden.Code, "您无权访问该租户的数据")
	tenantMissing   = exception.Of(exception.BadRequest.Code, "请求的租户标识未传递，请进行排查")
	visitForbidden  = exception.Of(exception.Forbidden.Code, "您无权切换租户")
)

// ignoreVisitPrefixes 不处理 visit-tenant-id 的路径（yudao.tenant.ignore-visit-urls）。
var ignoreVisitPrefixes = []string{"/admin-api/system/user/profile/", "/admin-api/system/auth/"}

// tenantContext 当前请求的租户，对应 Java TenantContextHolder。
type tenantContext struct {
	tenantID *int64
	ignore   bool
}

// Access 路由的访问规则。
type Access struct {
	// PermitAll Java @PermitAll：免登录。
	PermitAll bool
	// TenantIgnore Java @TenantIgnore：不校验租户，数据访问忽略租户。
	TenantIgnore bool
	// Permissions Java @PreAuthorize("@ss.hasAnyPermissions(...)") 的权限码，空表示只要求登录。
	Permissions []string
}

var (
	// Authenticated 需要登录、校验租户（默认）。
	Authenticated = Access{}
	// PermitAll 免登录，仍校验租户（如登录接口）。
	PermitAll = Access{PermitAll: true}
	// PermitAllTenantIgnore 免登录且忽略租户。
	PermitAllTenantIgnore = Access{PermitAll: true, TenantIgnore: true}
)

// RequirePermission 需要登录并拥有任一权限码，对应 @PreAuthorize("@ss.hasPermission('...')")。
func RequirePermission(permissions ...string) Access {
	return Access{Permissions: permissions}
}

// Authenticate 全局中间件，对应 Java TenantContextWebFilter + TokenAuthenticationFilter：
// 解析 tenant-id 请求头与访问令牌；令牌无效时按匿名处理，管理端只接受管理员令牌。
func Authenticate(backend security.Backend) gin.HandlerFunc {
	return func(c *gin.Context) {
		c.Set(backendKey, backend)
		c.Set(tenantContextKey, &tenantContext{tenantID: headerLong(c, security.TenantIDHeader)})
		token := security.ObtainAuthorization(c.GetHeader(security.TokenHeader), c.Query(security.TokenParameter))
		if token != "" {
			user, err := backend.CheckAccessToken(c.Request.Context(), token)
			var service *exception.ServiceError
			switch {
			case err == nil:
				// 管理端接口按 URL 前缀推断用户类型为管理员，类型不符时 Java 抛 AccessDeniedException
				if user.UserType != security.UserTypeAdmin {
					FailCode(c, exception.Forbidden)
					return
				}
				user.VisitTenantID = nil
				c.Set(loginUserKey, user)
			case errors.As(err, &service):
				// 令牌不存在或过期：免登录接口照常访问，受保护接口由守卫返回 401
			default:
				Fail(c, err)
				return
			}
		}
		c.Next()
	}
}

// headerLong 解析请求头里的编号，非整数按未传处理。
func headerLong(c *gin.Context, name string) *int64 {
	value := c.GetHeader(name)
	if value == "" {
		return nil
	}
	n, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return nil
	}
	return &n
}

// Guard 路由守卫，按 Java 的处理顺序：Spring Security 登录要求（401）→ TenantSecurityWebFilter（越权 403、
// 未传租户 400、租户无效按业务错误）→ TenantVisitContextInterceptor（切换租户）→ @PreAuthorize（403）。
func Guard(access Access) gin.HandlerFunc {
	return func(c *gin.Context) {
		user := LoginUser(c)
		if !access.PermitAll && user == nil {
			FailCode(c, exception.Unauthorized)
			return
		}
		context := currentTenant(c)
		backend, _ := c.Get(backendKey)
		securityBackend, _ := backend.(security.Backend)
		if user != nil {
			switch {
			case context.tenantID == nil:
				id := user.TenantID
				context.tenantID = &id
			case *context.tenantID != user.TenantID:
				slog.Error("越权访问租户", "userTenant", user.TenantID, "userId", user.ID, "tenantId", *context.tenantID, "path", c.Request.URL.Path)
				Fail(c, tenantForbidden)
				return
			}
		}
		if access.TenantIgnore {
			context.ignore = true
		} else {
			if context.tenantID == nil {
				slog.Error("未传递租户编号", "path", c.Request.URL.Path)
				Fail(c, tenantMissing)
				return
			}
			if securityBackend != nil {
				if err := securityBackend.ValidTenant(c.Request.Context(), *context.tenantID); err != nil {
					Fail(c, err)
					return
				}
			}
		}
		if user != nil && securityBackend != nil {
			if err := visitTenant(c, securityBackend, context, user); err != nil {
				Fail(c, err)
				return
			}
			// visitTenant 切换租户时换成带 VisitTenantID 的副本
			user = LoginUser(c)
		}
		if len(access.Permissions) > 0 && !user.IsVisiting() {
			ok, err := securityBackend.HasAnyPermissions(c.Request.Context(), user, *context.tenantID, access.Permissions...)
			if err != nil {
				Fail(c, err)
				return
			}
			if !ok {
				slog.Warn("没有该操作权限", "userId", user.ID, "path", c.Request.URL.Path)
				FailCode(c, exception.Forbidden)
				return
			}
		}
		c.Next()
	}
}

// visitTenant 对应 Java TenantVisitContextInterceptor#preHandle：visit-tenant-id 与当前租户不同、路径不在排除列表时，
// 要求 system:tenant:visit 权限（在用户自己的租户内判定），之后切换到目标租户并跳过权限码校验。
// 与 Java 一致，不校验目标租户是否存在、启用或过期。
func visitTenant(c *gin.Context, backend security.Backend, context *tenantContext, user *security.LoginUser) error {
	visit := headerLong(c, security.VisitTenantIDHeader)
	if visit == nil || (context.tenantID != nil && *visit == *context.tenantID) {
		return nil
	}
	for _, prefix := range ignoreVisitPrefixes {
		if strings.HasPrefix(c.Request.URL.Path, prefix) {
			return nil
		}
	}
	ok, err := backend.HasAnyPermissions(c.Request.Context(), user, *context.tenantID, security.VisitTenantPermission)
	if err != nil {
		return err
	}
	if !ok {
		return visitForbidden
	}
	visited := *user
	visited.VisitTenantID = visit
	c.Set(loginUserKey, &visited)
	context.tenantID = visit
	return nil
}

func currentTenant(c *gin.Context) *tenantContext {
	if value, ok := c.Get(tenantContextKey); ok {
		if context, ok := value.(*tenantContext); ok {
			return context
		}
	}
	context := &tenantContext{}
	c.Set(tenantContextKey, context)
	return context
}

// LoginUser 当前登录用户，匿名时为 nil。
func LoginUser(c *gin.Context) *security.LoginUser {
	if value, ok := c.Get(loginUserKey); ok {
		if user, ok := value.(*security.LoginUser); ok {
			return user
		}
	}
	return nil
}

// TenantScope 当前请求的租户作用域：@TenantIgnore 的路由为忽略租户；需要租户却没有时返回 400。
func TenantScope(c *gin.Context) (tenant.Scope, error) {
	context := currentTenant(c)
	if context.ignore {
		return tenant.Ignore("@TenantIgnore 接口"), nil
	}
	if context.tenantID == nil {
		return tenant.Scope{}, tenantMissing
	}
	return tenant.Of(*context.tenantID), nil
}

// RouteGroup 登记路由时一并登记访问规则，每条路由显式标出是否免登录、是否忽略租户与权限码。
type RouteGroup struct {
	group *gin.RouterGroup
}

// NewRouteGroup 包装 /admin-api 路由组。
func NewRouteGroup(group *gin.RouterGroup) RouteGroup {
	return RouteGroup{group: group}
}

// Handle 登记一条路由。
func (g RouteGroup) Handle(method, path string, access Access, handler gin.HandlerFunc) {
	g.group.Handle(method, path, Guard(access), handler)
}

// NoRoute 未匹配的路由：未登录返回 401，已登录返回 404（Java 先经 Spring Security，再到 NoResourceFoundException）。
func NoRoute(c *gin.Context) {
	if LoginUser(c) == nil {
		FailCode(c, exception.Unauthorized)
		return
	}
	Fail(c, exception.Of(exception.NotFound.Code, "请求地址不存在:"+strings.TrimPrefix(c.Request.URL.Path, "/")))
}

// NoMethod 方法不匹配：未登录返回 401，已登录按 HttpRequestMethodNotSupportedException 返回 405。
func NoMethod(c *gin.Context) {
	if LoginUser(c) == nil {
		FailCode(c, exception.Unauthorized)
		return
	}
	Fail(c, exception.Of(exception.MethodNotAllowed.Code, "请求方法不正确:Request method '"+c.Request.Method+"' is not supported"))
}

// ClientIP 对应 Hutool ServletUtil#getClientIP：依次读代理头，取第一个非 unknown 的地址，最后用连接地址。
func ClientIP(c *gin.Context) string {
	for _, header := range []string{"X-Forwarded-For", "X-Real-IP", "Proxy-Client-IP", "WL-Proxy-Client-IP", "HTTP_CLIENT_IP", "HTTP_X_FORWARDED_FOR"} {
		value := c.GetHeader(header)
		if value == "" {
			continue
		}
		for _, part := range strings.Split(value, ",") {
			part = strings.TrimSpace(part)
			if part != "" && !strings.EqualFold(part, "unknown") {
				return part
			}
		}
	}
	host := c.Request.RemoteAddr
	if index := strings.LastIndex(host, ":"); index >= 0 {
		host = host[:index]
	}
	return strings.Trim(host, "[]")
}

// UserAgent 请求的 User-Agent，没有时为空串。
func UserAgent(c *gin.Context) string {
	return c.GetHeader("User-Agent")
}
