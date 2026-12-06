package apilog

import "strings"

//go:generate go run gen_routes.go -java ${YUDAO_JAVA_ROOT}

// Route 一条路由在访问日志里的元数据，对应 Java 控制器类上的 @Tag(name)、方法上的 @Operation(summary) 与
// @ApiAccessLog（ApiAccessLogFilter#buildApiAccessLog）。
type Route struct {
	// Module operate_module：@Tag.name。
	Module string
	// Name operate_name：@Operation.summary。
	Name string
	// OperateType @ApiAccessLog(operateType) 的第一个值；-1 表示按 HTTP 方法推断（OperateTypeOf）。
	OperateType int
	// Disabled @ApiAccessLog(enable = false)：不记访问日志。
	Disabled bool
	// RequestDisabled @ApiAccessLog(requestEnable = false)：访问日志不记 request_params（错误日志照常记）。
	RequestDisabled bool
	// SanitizeKeys @ApiAccessLog(sanitizeKeys)：在默认敏感键之外再删除的键。
	SanitizeKeys []string
}

// familySanitizeKeys 在 Java 注解之外有意多删的键（go/AGENTS.md 第 13 节）：参数配置的创建与修改不把配置值写进
// API 日志。配置值可能是不可见配置（visible=false）里的凭据，而能看 API 日志的权限与参数配置的权限相互独立；
// Java 这两个接口没有 @ApiAccessLog(sanitizeKeys)，会原样记下 value。
var familySanitizeKeys = map[string][]string{
	"POST /admin-api/infra/config/create": {"value"},
	"PUT /admin-api/infra/config/update":  {"value"},
}

// LookupRoute 按 HTTP 方法与 Gin 路由模式（含 /admin-api 前缀，`:参数` 与 `*参数`）查 Java 路由的元数据，
// 并合入 familySanitizeKeys。
func LookupRoute(method, ginPattern string) (Route, bool) {
	key := method + " " + SpringPattern(ginPattern)
	route, ok := javaRoutes[key]
	if extra := familySanitizeKeys[key]; ok && len(extra) > 0 {
		route.SanitizeKeys = append(append([]string(nil), route.SanitizeKeys...), extra...)
	}
	return route, ok
}

// SpringPattern 把 Gin 路由模式换成 Spring 写法：`:id` → `{id}`，结尾的 `*path` → `**`。
func SpringPattern(ginPattern string) string {
	parts := strings.Split(ginPattern, "/")
	for i, part := range parts {
		switch {
		case strings.HasPrefix(part, ":"):
			parts[i] = "{" + part[1:] + "}"
		case strings.HasPrefix(part, "*"):
			parts[i] = "**"
		}
	}
	return strings.Join(parts, "/")
}

// 操作分类，对应 Java OperateTypeEnum。
const (
	OperateOther  = 0
	OperateGet    = 1
	OperateCreate = 2
	OperateUpdate = 3
	OperateDelete = 4
	OperateExport = 5
	OperateImport = 6
)

// OperateTypeOf ApiAccessLogFilter#parseOperateLogType：GET 查询、POST 新增、PUT 修改、DELETE 删除，其它方法为 OTHER。
func OperateTypeOf(route Route, method string) int {
	if route.OperateType >= 0 {
		return route.OperateType
	}
	switch method {
	case "GET":
		return OperateGet
	case "POST":
		return OperateCreate
	case "PUT":
		return OperateUpdate
	case "DELETE":
		return OperateDelete
	}
	return OperateOther
}
