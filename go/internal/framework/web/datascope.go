package web

import (
	"errors"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/datapermission"
)

const dataScopeKey = "yudao.dataScope"

// errDataScopeTenant 已登录却没有租户：Java 查用户角色时 TenantContextHolder#getRequiredTenantId 抛异常，不放开数据范围。
var errDataScopeTenant = errors.New("查询数据权限时 TenantContextHolder 不存在租户编号")

// DataScope 当前请求的部门数据范围，对应 Java DeptDataPermissionRule#getExpression：
//   - 未登录、非管理员：规则不生效；
//   - 正在访问其它租户（visit-tenant-id）：跳过数据权限（skipPermissionCheck）；
//   - 其余按当前租户查询登录用户的部门数据权限，同一请求只查一次（Java 缓存在 LoginUser 的 context）。
//
// 与 TenantScope 一样先判定路由登记的权限码（Authorize，同一请求只判定一次），单独调用也不会越过 @PreAuthorize。
func DataScope(c *gin.Context) (datapermission.Scope, error) {
	if err := Authorize(c); err != nil {
		return datapermission.Scope{}, err
	}
	if value, ok := c.Get(dataScopeKey); ok {
		if scope, ok := value.(datapermission.Scope); ok {
			return scope, nil
		}
	}
	scope, err := resolveDataScope(c)
	if err != nil {
		return datapermission.Scope{}, err
	}
	c.Set(dataScopeKey, scope)
	return scope, nil
}

func resolveDataScope(c *gin.Context) (datapermission.Scope, error) {
	user := LoginUser(c)
	if user == nil {
		return datapermission.Ignore("未登录，数据权限规则不生效"), nil
	}
	if user.UserType != enums.UserTypeAdmin {
		return datapermission.Ignore("非管理员，数据权限规则不生效"), nil
	}
	if user.IsVisiting() {
		return datapermission.Ignore("跨租户访问 skipPermissionCheck"), nil
	}
	backend := backendOf(c)
	context := currentTenant(c)
	if backend == nil || context.tenantID == nil {
		return datapermission.Scope{}, errDataScopeTenant
	}
	permission, err := backend.GetDeptDataPermission(c.Request.Context(), *context.tenantID, user.ID)
	if err != nil {
		return datapermission.Scope{}, err
	}
	return datapermission.Of(user.ID, permission), nil
}
