package logger

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// AccessLogRespVO 管理后台 - API 访问日志 Response VO。
type AccessLogRespVO struct {
	ID              web.Long `json:"id"`
	TraceID         string   `json:"traceId"`
	UserID          web.Long `json:"userId"`
	UserType        int      `json:"userType"`
	ApplicationName string   `json:"applicationName"`
	RequestMethod   string   `json:"requestMethod"`
	RequestURL      string   `json:"requestUrl"`
	RequestParams   *string  `json:"requestParams"`
	ResponseBody    *string  `json:"responseBody"`
	UserIP          string   `json:"userIp"`
	UserAgent       string   `json:"userAgent"`
	OperateModule   *string  `json:"operateModule"`
	OperateName     *string  `json:"operateName"`
	OperateType     *int     `json:"operateType"`
	BeginTime       web.Time `json:"beginTime"`
	EndTime         web.Time `json:"endTime"`
	Duration        int      `json:"duration"`
	ResultCode      int      `json:"resultCode"`
	ResultMsg       *string  `json:"resultMsg"`
	CreateTime      web.Time `json:"createTime"`
}

func accessRespOf(row model.APIAccessLog) AccessLogRespVO {
	return AccessLogRespVO{
		ID: web.Long(row.ID), TraceID: row.TraceID, UserID: web.Long(row.UserID), UserType: row.UserType,
		ApplicationName: row.ApplicationName, RequestMethod: row.RequestMethod, RequestURL: row.RequestURL,
		RequestParams: row.RequestParams, ResponseBody: row.ResponseBody, UserIP: row.UserIP, UserAgent: row.UserAgent,
		OperateModule: row.OperateModule, OperateName: row.OperateName, OperateType: row.OperateType,
		BeginTime: web.Time(row.BeginTime), EndTime: web.Time(row.EndTime), Duration: row.Duration,
		ResultCode: row.ResultCode, ResultMsg: row.ResultMsg, CreateTime: web.Time(row.CreateTime),
	}
}

// ErrorLogRespVO 管理后台 - API 错误日志 Response VO（processUserId 在 Java VO 里是 Integer）。
type ErrorLogRespVO struct {
	ID                        web.Long  `json:"id"`
	TraceID                   string    `json:"traceId"`
	UserID                    web.Long  `json:"userId"`
	UserType                  int       `json:"userType"`
	ApplicationName           string    `json:"applicationName"`
	RequestMethod             string    `json:"requestMethod"`
	RequestURL                string    `json:"requestUrl"`
	RequestParams             string    `json:"requestParams"`
	UserIP                    string    `json:"userIp"`
	UserAgent                 string    `json:"userAgent"`
	ExceptionTime             web.Time  `json:"exceptionTime"`
	ExceptionName             string    `json:"exceptionName"`
	ExceptionMessage          string    `json:"exceptionMessage"`
	ExceptionRootCauseMessage string    `json:"exceptionRootCauseMessage"`
	ExceptionStackTrace       string    `json:"exceptionStackTrace"`
	ExceptionClassName        string    `json:"exceptionClassName"`
	ExceptionFileName         string    `json:"exceptionFileName"`
	ExceptionMethodName       string    `json:"exceptionMethodName"`
	ExceptionLineNumber       int       `json:"exceptionLineNumber"`
	ProcessStatus             int       `json:"processStatus"`
	ProcessTime               *web.Time `json:"processTime"`
	ProcessUserID             *web.Long `json:"processUserId"`
	CreateTime                web.Time  `json:"createTime"`
}

func errorRespOf(row model.APIErrorLog) ErrorLogRespVO {
	return ErrorLogRespVO{
		ID: web.Long(row.ID), TraceID: row.TraceID, UserID: web.Long(row.UserID), UserType: row.UserType,
		ApplicationName: row.ApplicationName, RequestMethod: row.RequestMethod, RequestURL: row.RequestURL,
		RequestParams: row.RequestParams, UserIP: row.UserIP, UserAgent: row.UserAgent,
		ExceptionTime: web.Time(row.ExceptionTime), ExceptionName: row.ExceptionName,
		ExceptionMessage: row.ExceptionMessage, ExceptionRootCauseMessage: row.ExceptionRootCauseMessage,
		ExceptionStackTrace: row.ExceptionStackTrace, ExceptionClassName: row.ExceptionClassName,
		ExceptionFileName: row.ExceptionFileName, ExceptionMethodName: row.ExceptionMethodName,
		ExceptionLineNumber: row.ExceptionLineNumber, ProcessStatus: row.ProcessStatus,
		ProcessTime: web.TimePtr(row.ProcessTime), ProcessUserID: web.LongPtr(row.ProcessUserID),
		CreateTime: web.Time(row.CreateTime),
	}
}

// Handler 管理后台 - API 访问日志、API 错误日志。
type Handler struct {
	service *Service
	dicts   dict.DictAPI
}

// NewHandler 构造 API 日志 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts dict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/api-access-log/export-excel", web.RequirePermission("infra:api-access-log:export"), h.exportAccessLog,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("applicationName", "string", false),
		web.QueryParam("requestUrl", "string", false),
		web.QueryParam("beginTime", "[]string", false),
		web.QueryParam("duration", "integer", false),
		web.QueryParam("resultCode", "integer", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/infra/api-error-log/export-excel", web.RequirePermission("infra:api-error-log:export"), h.exportErrorLog,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("applicationName", "string", false),
		web.QueryParam("requestUrl", "string", false),
		web.QueryParam("exceptionTime", "[]string", false),
		web.QueryParam("processStatus", "integer", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/infra/api-access-log/get", web.RequirePermission("infra:api-access-log:query"), h.getAccessLog, web.QueryParam("id", "integer", true), web.Result[AccessLogRespVO]())
	routes.Handle(http.MethodGet, "/infra/api-access-log/page", web.RequirePermission("infra:api-access-log:query"), h.accessLogPage,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("applicationName", "string", false),
		web.QueryParam("requestUrl", "string", false),
		web.QueryParam("beginTime", "[]string", false),
		web.QueryParam("duration", "integer", false),
		web.QueryParam("resultCode", "integer", false),
		web.Result[web.PageResult[AccessLogRespVO]]())
	routes.Handle(http.MethodPut, "/infra/api-error-log/update-status", web.RequirePermission("infra:api-error-log:update-status"), h.updateErrorLogStatus,
		web.QueryParam("id", "integer", true),
		web.QueryParam("processStatus", "integer", true),
		web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/api-error-log/get", web.RequirePermission("infra:api-error-log:query"), h.getErrorLog, web.QueryParam("id", "integer", true), web.Result[ErrorLogRespVO]())
	routes.Handle(http.MethodGet, "/infra/api-error-log/page", web.RequirePermission("infra:api-error-log:query"), h.errorLogPage,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("applicationName", "string", false),
		web.QueryParam("requestUrl", "string", false),
		web.QueryParam("exceptionTime", "[]string", false),
		web.QueryParam("processStatus", "integer", false),
		web.Result[web.PageResult[ErrorLogRespVO]]())
}

func (h *Handler) getAccessLog(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetAccessLog(c.Request.Context(), scope, id)
	web.Respond(c, resp, err)
}

// bindAccessLogPage 绑定 ApiAccessLogPageReqVO（@Valid），再取租户作用域（先做权限校验）。
func bindAccessLogPage(c *gin.Context) (*AccessLogPageReq, tenant.Scope, error) {
	b := web.BindQuery(c)
	req := &AccessLogPageReq{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"),
		ApplicationName: b.String("applicationName"), RequestURL: b.String("requestUrl"),
		BeginTime: b.TimeRange("beginTime", web.SchemaThenFormat), Duration: b.Int("duration"), ResultCode: b.Int("resultCode"),
	}
	if err := b.Err(); err != nil {
		return nil, tenant.Scope{}, err
	}
	scope, err := web.TenantScope(c)
	return req, scope, err
}

func (h *Handler) accessLogPage(c *gin.Context) {
	req, scope, err := bindAccessLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetAccessLogPage(c.Request.Context(), scope, req)
	web.Respond(c, resp, err)
}

func (h *Handler) updateErrorLogStatus(c *gin.Context) {
	params := web.ParamsOf(c)
	id, err := params.RequiredLong("id")
	if err != nil {
		web.Fail(c, err)
		return
	}
	status, err := params.RequiredInt("processStatus")
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateErrorLogProcess(c.Request.Context(), scope, id, status, web.Operator(c)))
}

func (h *Handler) getErrorLog(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetErrorLog(c.Request.Context(), scope, id)
	web.Respond(c, resp, err)
}

// bindErrorLogPage 绑定 ApiErrorLogPageReqVO（@Valid），再取租户作用域（先做权限校验）。
func bindErrorLogPage(c *gin.Context) (*ErrorLogPageReq, tenant.Scope, error) {
	b := web.BindQuery(c)
	req := &ErrorLogPageReq{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"),
		ApplicationName: b.String("applicationName"), RequestURL: b.String("requestUrl"),
		ExceptionTime: b.TimeRange("exceptionTime", web.FormatThenSchema), ProcessStatus: b.Int("processStatus"),
	}
	if err := b.Err(); err != nil {
		return nil, tenant.Scope{}, err
	}
	scope, err := web.TenantScope(c)
	return req, scope, err
}

func (h *Handler) errorLogPage(c *gin.Context) {
	req, scope, err := bindErrorLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetErrorLogPage(c.Request.Context(), scope, req)
	web.Respond(c, resp, err)
}

// exportAccessLog ApiAccessLogController#exportApiAccessLogExcel：API 访问日志.xls，工作表「数据」。
func (h *Handler) exportAccessLog(c *gin.Context) {
	req, scope, err := bindAccessLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetAccessLogPage(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := dict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "日志主键", "链路追踪编号", "用户编号", "用户类型", "应用名", "请求方法名", "请求地址",
		"请求参数", "响应结果", "用户 IP", "浏览器 UA", "操作模块", "操作名", "操作分类", "开始请求时间", "结束请求时间",
		"执行时长", "结果码", "结果提示")
	for _, row := range page.List {
		userType, err := excel.DictCell(dicts, enums.DictTypeUserType, row.UserType)
		if err != nil {
			web.Fail(c, err)
			return
		}
		operateType, err := excel.DictCell(dicts, enums.DictTypeOperateType, row.OperateType)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.TraceID), excel.Long(row.UserID), userType,
			excel.Text(row.ApplicationName), excel.Text(row.RequestMethod), excel.Text(row.RequestURL),
			excel.TextOf(row.RequestParams), excel.TextOf(row.ResponseBody), excel.Text(row.UserIP),
			excel.Text(row.UserAgent), excel.TextOf(row.OperateModule), excel.TextOf(row.OperateName), operateType,
			excel.DateTime(row.BeginTime), excel.DateTime(row.EndTime), excel.Int(row.Duration), excel.Int(row.ResultCode),
			excel.TextOf(row.ResultMsg))
	}
	excel.Write(c, "API 访问日志.xls", sheet)
}

// exportErrorLog ApiErrorLogController#exportApiErrorLogExcel：API 错误日志.xls，工作表「数据」。处理用户编号在 Java
// VO 里是 Integer，写数值单元格。
func (h *Handler) exportErrorLog(c *gin.Context) {
	req, scope, err := bindErrorLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetErrorLogPage(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := dict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "编号", "链路追踪编号", "用户编号", "用户类型", "应用名", "请求方法名", "请求地址",
		"请求参数", "用户 IP", "浏览器 UA", "异常发生时间", "异常名", "异常导致的消息", "异常导致的根消息", "异常的栈轨迹",
		"异常发生的类全名", "异常发生的类文件", "异常发生的方法名", "异常发生的方法所在行", "处理状态", "处理时间",
		"处理用户编号", "创建时间")
	for _, row := range page.List {
		userType, err := excel.DictCell(dicts, enums.DictTypeUserType, row.UserType)
		if err != nil {
			web.Fail(c, err)
			return
		}
		processStatus, err := excel.DictCell(dicts, enums.DictTypeAPIErrorLogProcessStatus, row.ProcessStatus)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.TraceID), excel.Long(row.UserID), userType,
			excel.Text(row.ApplicationName), excel.Text(row.RequestMethod), excel.Text(row.RequestURL),
			excel.Text(row.RequestParams), excel.Text(row.UserIP), excel.Text(row.UserAgent),
			excel.DateTime(row.ExceptionTime), excel.Text(row.ExceptionName), excel.Text(row.ExceptionMessage),
			excel.Text(row.ExceptionRootCauseMessage), excel.Text(row.ExceptionStackTrace),
			excel.Text(row.ExceptionClassName), excel.Text(row.ExceptionFileName), excel.Text(row.ExceptionMethodName),
			excel.Int(row.ExceptionLineNumber), processStatus, excel.DateTimeOf(row.ProcessTime),
			excel.IntOf(row.ProcessUserID), excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "API 错误日志.xls", sheet)
}
