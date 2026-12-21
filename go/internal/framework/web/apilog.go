package web

import (
	"bytes"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/security"
)

// APILogConfig API 访问日志与错误日志的配置。
type APILogConfig struct {
	// Dispatcher 异步写入；nil 时两种日志都不记。
	Dispatcher *apilog.Dispatcher
	// AccessLogEnable yudao.access-log.enable（Java 缺省开启，固定 Java 的 local profile 关闭）；错误日志没有开关。
	AccessLogEnable bool
}

const apiLogStateKey = "yudao.apiLog"

// apiLogState 一次请求里访问日志与错误日志用到的请求属性（Java 的 request attribute）。
type apiLogState struct {
	config APILogConfig
	// body 缓存的 JSON 请求体（CacheRequestBodyFilter），非 JSON 请求或超出上限时为 nil。
	body []byte
	// route 匹配到的处理器（ApiAccessLogInterceptor 设置的 HANDLER_METHOD），过滤器阶段失败时为 nil。
	route *apilog.Route
	// result 经统一响应写出的 CommonResult（GlobalResponseBodyHandler 设置的 common_result）；
	// 过滤器直接写出的错误响应不设置。
	result *resultCode
	// userTenant 切换租户前的租户（TenantVisitContextInterceptor#afterCompletion 换回用户自己的租户）。
	userTenant *int64
}

type resultCode struct {
	code int
	msg  string
}

func apiLogStateOf(c *gin.Context) *apiLogState {
	if value, ok := c.Get(apiLogStateKey); ok {
		state, _ := value.(*apiLogState)
		return state
	}
	return nil
}

// APILog 全局中间件，放在 CORS 之后、认证之前，对应 Java 的 CacheRequestBodyFilter 与 ApiAccessLogFilter（在
// TenantContextWebFilter 里层、Spring Security 外层）：
//   - 缓存 JSON 请求体（Content-Type 以 application/json 开头，不区分大小写），供访问日志与错误日志读取；
//   - /admin-api、/app-api 下的请求在进入之前取参数表与请求体，结束后写访问日志。
func APILog(config APILogConfig) gin.HandlerFunc {
	return func(c *gin.Context) {
		begin := time.Now()
		state := &apiLogState{config: config}
		c.Set(apiLogStateKey, state)
		if config.Dispatcher == nil {
			c.Next()
			return
		}
		if strings.HasPrefix(strings.ToLower(c.GetHeader("Content-Type")), "application/json") {
			state.body = cacheBody(c.Request)
		}
		if !config.AccessLogEnable || !isAPIPath(c.Request.URL.Path) {
			c.Next()
			return
		}
		// 提前取参数，避免之后的处理改动（ApiAccessLogFilter#doFilterInternal）
		params := paramMapOf(c)
		c.Next()
		submitAccessLog(c, state, begin, params)
	}
}

// cacheBody 读入整个请求体（上限与 BindJSON 相同）并放回，之后的读取看到同样的字节与同样的读取错误。
// 超出上限或读取失败时不缓存。
func cacheBody(r *http.Request) []byte {
	buffer, err := io.ReadAll(io.LimitReader(r.Body, maxBodyBytes+1))
	rest := io.Reader(r.Body)
	if err != nil {
		rest = errorReader{err}
	}
	r.Body = readCloser{io.MultiReader(bytes.NewReader(buffer), rest), r.Body}
	if err != nil || len(buffer) > maxBodyBytes {
		return nil
	}
	return buffer
}

type errorReader struct{ err error }

func (r errorReader) Read([]byte) (int, error) { return 0, r.err }

// paramMapOf hutool getParamMap：Servlet 参数表（查询串与请求体参数）。
func paramMapOf(c *gin.Context) apilog.ParamMap {
	params := ParamsOf(c)
	var list []apilog.Param
	for _, name := range paramNames(c, params) {
		list = append(list, apilog.Param{Name: name, Values: params.valuesOf(name)})
	}
	return apilog.NewParamMap(list)
}

// userIDAndType WebFrameworkUtils#getLoginUserId、getLoginUserType：令牌认证成功后的登录用户；匿名时用户编号为 0，
// 类型按路径前缀（/admin-api 管理员、/app-api 会员，其它为 0）。
func userIDAndType(c *gin.Context) (int64, int) {
	if user := LoginUser(c); user != nil {
		return user.ID, user.UserType
	}
	userType, _ := expectedUserType(c.Request.URL.Path)
	return 0, userType
}

// logTenantID 写日志时的租户，与业务查询是否忽略租户无关：Java TenantSecurityWebFilter 只在忽略租户的 URL 且没有
// 租户编号时持久置 ignore（这时租户也为空），@TenantIgnore 切面在处理器返回后恢复原状态，所以写访问日志（过滤器
// 返回时）与错误日志（异常处理器）时，有租户编号就按它写，没有时为 0（列默认值，ApiAccessLogServiceImpl 忽略租户插入）。
func logTenantID(tenantID *int64) int64 {
	if tenantID == nil {
		return 0
	}
	return *tenantID
}

func submitAccessLog(c *gin.Context, state *apiLogState, begin time.Time, params apilog.ParamMap) {
	route := state.route
	if route != nil && route.Disabled {
		return
	}
	userID, userType := userIDAndType(c)
	end := time.Now()
	log := apilog.AccessLog{
		UserID: userID, UserType: userType, ApplicationName: apilog.ApplicationName,
		RequestMethod: c.Request.Method, RequestURL: requestURI(c), UserIP: ClientIP(c), UserAgent: UserAgent(c),
		BeginTime: begin, EndTime: end, Duration: int(end.Sub(begin).Milliseconds()),
	}
	if state.result != nil {
		log.ResultCode, log.ResultMsg = state.result.code, state.result.msg
	}
	if route == nil || !route.RequestDisabled {
		text := apilog.AccessRequestParams(params, state.body, logSanitizeKeys(c, state))
		log.RequestParams = &text
	}
	if route != nil {
		operateType := apilog.OperateTypeOf(*route, c.Request.Method)
		log.OperateType = &operateType
		if route.Module != "" {
			module := route.Module
			log.OperateModule = &module
		}
		if route.Name != "" {
			name := route.Name
			log.OperateName = &name
		}
	}
	context := currentTenant(c)
	tenantID := context.tenantID
	if state.userTenant != nil {
		tenantID = state.userTenant
	}
	log.TenantID = logTenantID(tenantID)
	state.config.Dispatcher.SubmitAccess(log)
}

// logSanitizeKeys 日志请求参数在默认敏感键之外再删的键：匹配到处理器后用其 @ApiAccessLog(sanitizeKeys)（已合入
// 有意多删的键）；过滤器阶段提前结束（认证失败、租户校验等，还没有处理器）或没有匹配到路由（404、405）时只取
// 有意多删的键（apilog.FamilySanitizeKeys），与处理器的元数据各自独立。
func logSanitizeKeys(c *gin.Context, state *apiLogState) []string {
	if state.route != nil {
		return state.route.SanitizeKeys
	}
	return apilog.FamilySanitizeKeys(c.Request.Method, c.FullPath(), c.Request.URL.Path)
}

// requestURI HttpServletRequest#getRequestURI：请求行里的路径，不含查询串、不解码。
func requestURI(c *gin.Context) string {
	if path, _, _ := strings.Cut(c.Request.RequestURI, "?"); strings.HasPrefix(path, "/") {
		return path
	}
	return c.Request.URL.EscapedPath()
}

// submitErrorLog GlobalExceptionHandler#createExceptionLog：系统异常（defaultExceptionHandler）时写错误日志，
// 租户取当时的租户（切换租户后是访问的租户）。
func submitErrorLog(c *gin.Context, exception apilog.Exception) {
	state := apiLogStateOf(c)
	if state == nil || state.config.Dispatcher == nil {
		return
	}
	userID, userType := userIDAndType(c)
	context := currentTenant(c)
	log := apilog.ErrorLog{
		UserID: userID, UserType: userType, ApplicationName: apilog.ApplicationName,
		RequestMethod: c.Request.Method, RequestURL: requestURI(c),
		RequestParams: apilog.ErrorRequestParams(paramMapOf(c), state.body, logSanitizeKeys(c, state)),
		UserIP:        ClientIP(c), UserAgent: UserAgent(c), ExceptionTime: time.Now(),
		ExceptionName: exception.Name, ExceptionMessage: exception.Message,
		ExceptionRootCauseMessage: exception.RootCauseMessage, ExceptionStackTrace: exception.StackTrace,
		ExceptionClassName: exception.ClassName, ExceptionFileName: exception.FileName,
		ExceptionMethodName: exception.MethodName, ExceptionLineNumber: exception.LineNumber,
		Operator: Operator(c), TenantID: logTenantID(context.tenantID),
	}
	state.config.Dispatcher.SubmitError(log)
}

// recordResult 统一响应写出 CommonResult 时记下结果码（GlobalResponseBodyHandler#beforeBodyWrite）。
func recordResult(c *gin.Context, code int, msg string) {
	if state := apiLogStateOf(c); state != nil {
		state.result = &resultCode{code: code, msg: msg}
	}
}

// markHandler 匹配到处理器（ApiAccessLogInterceptor#preHandle 设置 HANDLER_METHOD）：之后的访问日志带上
// 模块、操作名与 @ApiAccessLog 配置，错误日志按其 sanitizeKeys 脱敏。
func markHandler(c *gin.Context) {
	state := apiLogStateOf(c)
	if state == nil {
		return
	}
	route, ok := apilog.LookupRoute(c.Request.Method, c.FullPath())
	if !ok {
		// 每条已登记的路由都应在表里（TestRegisteredRoutesHaveJavaMetadata）；万一没有，按没有注解处理
		route = apilog.Route{OperateType: -1}
	}
	state.route = &route
}

// rememberUserTenant 切换租户前记下用户自己的租户（访问日志在 afterCompletion 换回后写入）。
func rememberUserTenant(c *gin.Context, user *security.LoginUser) {
	if state := apiLogStateOf(c); state != nil {
		id := user.TenantID
		state.userTenant = &id
	}
}

// MarkExport 生成模块没有静态 Java 注解表，由导出接口显式标记 @ApiAccessLog(operateType = EXPORT)。
func MarkExport(c *gin.Context) {
	if state := apiLogStateOf(c); state != nil && state.route != nil {
		state.route.OperateType = apilog.OperateExport
	}
}
