package apilog

import (
	pathpkg "path"
	"slices"
	"strings"
)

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

// familySanitizeKeys 在 Java 注解之外有意多删的键（go/AGENTS.md 第 13 节），能看 API 日志的权限与这些接口的权限
// 相互独立，Java 这些接口没有 @ApiAccessLog(sanitizeKeys)，会原样记下：
//   - 参数配置的创建与修改不记 value：可能是不可见配置（visible=false）里的凭据；
//   - 文件登记不记 url：前端直传后登记的地址可能带预签名查询串或用户信息（业务记录本身去掉查询串，见 file.removeURLQuery）；
//   - 社交登录、绑定不记授权码与 state，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记令牌；
//   - 短信登录、找回密码不记短信验证码（手机号照记，其它接口同名的 code 参数不受影响）。
//
// 只用于脱敏，与是否匹配到处理器无关：认证、租户等过滤器提前结束时访问日志没有处理器信息，同样要删（FamilySanitizeKeys）。
var familySanitizeKeys = map[string][]string{
	"POST /admin-api/infra/config/create": {"value"},
	"PUT /admin-api/infra/config/update":  {"value"},
	"POST /admin-api/infra/file/create":   {"url"},
	"POST /app-api/infra/file/create":     {"url"},
	// 社交授权码与 state、客户端密钥、批量删除的访问令牌（单个 accessToken 已在 Java 默认的脱敏键里）
	"POST /admin-api/system/auth/login":                 {"socialCode", "socialState"},
	"POST /admin-api/system/auth/social-login":          {"code", "state"},
	"POST /admin-api/system/social-user/bind":           {"code", "state"},
	"POST /admin-api/system/social-client/create":       {"clientSecret"},
	"PUT /admin-api/system/social-client/update":        {"clientSecret"},
	"POST /admin-api/system/oauth2-client/create":       {"secret"},
	"PUT /admin-api/system/oauth2-client/update":        {"secret"},
	"DELETE /admin-api/system/oauth2-token/delete-list": {"accessTokens"},
	// 短信验证码（找回密码的新密码已在默认脱敏键 password 里）
	"POST /admin-api/system/auth/sms-login":      {"code"},
	"POST /admin-api/system/auth/reset-password": {"code"},
}

// LookupRoute 按 HTTP 方法与 Gin 路由模式（含 /admin-api 前缀，`:参数` 与 `*参数`）查 Java 路由的元数据，
// 并合入 familySanitizeKeys。没有同一模式时再按模式加 `/**` 查：Spring 结尾的 `/**` 也匹配零段（文件下载
// `/{configId}/get/**` 同时匹配不带尾斜杠的 `/{configId}/get`，Go 为此另登记一条路由）。
func LookupRoute(method, ginPattern string) (Route, bool) {
	key := routeKey(method, ginPattern)
	route, ok := javaRoutes[key]
	if !ok && !strings.HasSuffix(key, "/**") {
		if route, ok = javaRoutes[key+"/**"]; ok {
			key += "/**"
		}
	}
	if extra := familySanitizeKeys[key]; ok && len(extra) > 0 {
		route.SanitizeKeys = append(append([]string(nil), route.SanitizeKeys...), extra...)
	}
	return route, ok
}

// FamilySanitizeKeys 取 familySanitizeKeys 的副本（没有时为 nil）。过滤器阶段结束、还没有匹配处理器（没有
// LookupRoute 的结果）时，日志按它脱敏，模块、操作名与 @ApiAccessLog 配置仍然不带：
//   - 匹配到路由（ginPattern 非空）：按 HTTP 方法与路由模式取；
//   - 没有匹配到路由（404、405，包括 Go 没有登记的 /app-api/infra/file/create）：按规整后的请求路径（path.Clean）
//     与规则里的路径逐个比较，不看方法，取所有同路径规则的键。只用于多删参数，不当作处理器元数据。
func FamilySanitizeKeys(method, ginPattern, requestPath string) []string {
	if ginPattern != "" {
		extra := familySanitizeKeys[routeKey(method, ginPattern)]
		if len(extra) == 0 {
			return nil
		}
		return append([]string(nil), extra...)
	}
	if requestPath == "" {
		return nil
	}
	requestPath = pathpkg.Clean(requestPath)
	var keys []string
	for _, rule := range sortedFamilyRules {
		if rule.path == requestPath && !slices.Contains(keys, rule.key) {
			keys = append(keys, rule.key)
		}
	}
	return keys
}

// sortedFamilyRules familySanitizeKeys 展开成（路径, 键）并排序，未匹配路由时按路径查找，结果顺序固定。
var sortedFamilyRules = func() []struct{ path, key string } {
	var rules []struct{ path, key string }
	for route, keys := range familySanitizeKeys {
		_, path, _ := strings.Cut(route, " ")
		for _, key := range keys {
			rules = append(rules, struct{ path, key string }{path, key})
		}
	}
	slices.SortFunc(rules, func(a, b struct{ path, key string }) int {
		return strings.Compare(a.path+" "+a.key, b.path+" "+b.key)
	})
	return rules
}()

// routeKey 路由表的键。HEAD 由 GET 映射处理（Spring 没有单独的 HEAD 映射），元数据按 GET 查；
// operate_type 仍按实际请求方法推断（OperateTypeOf，HEAD 为 OTHER）。
func routeKey(method, ginPattern string) string {
	if method == "HEAD" {
		method = "GET"
	}
	return method + " " + SpringPattern(ginPattern)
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
