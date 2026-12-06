package web

import (
	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/tenant"
)

// Respond err 不为空时按 Fail 输出，否则按 Success 输出 data。
func Respond[T any](c *gin.Context, data T, err error) {
	if err != nil {
		Fail(c, err)
		return
	}
	Success(c, data)
}

// RespondTrue err 不为空时按 Fail 输出，否则输出 `CommonResult<Boolean>` 的 true。
func RespondTrue(c *gin.Context, err error) {
	Respond(c, true, err)
}

// Scopes 当前请求的租户作用域与部门数据范围。
func Scopes(c *gin.Context) (tenant.Scope, datapermission.Scope, error) {
	ts, err := TenantScope(c)
	if err != nil {
		return tenant.Scope{}, datapermission.Scope{}, err
	}
	ds, err := DataScope(c)
	return ts, ds, err
}

// Bind 绑定并校验 JSON 请求体到新建的 T。
func Bind[T any](c *gin.Context) (*T, error) {
	req := new(T)
	if err := BindJSON(c, req); err != nil {
		return nil, err
	}
	return req, nil
}
