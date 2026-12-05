package logger

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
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

// Handler 管理后台 - API 访问日志、API 错误日志。导出 Excel 在 Excel 阶段实现。
type Handler struct {
	service *Service
}

// NewHandler 构造 API 日志 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/api-access-log/get", web.RequirePermission("infra:api-access-log:query"), h.getAccessLog)
	routes.Handle(http.MethodGet, "/infra/api-access-log/page", web.RequirePermission("infra:api-access-log:query"), h.accessLogPage)
	routes.Handle(http.MethodPut, "/infra/api-error-log/update-status", web.RequirePermission("infra:api-error-log:update-status"), h.updateErrorLogStatus)
	routes.Handle(http.MethodGet, "/infra/api-error-log/get", web.RequirePermission("infra:api-error-log:query"), h.getErrorLog)
	routes.Handle(http.MethodGet, "/infra/api-error-log/page", web.RequirePermission("infra:api-error-log:query"), h.errorLogPage)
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

func (h *Handler) accessLogPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &AccessLogPageReq{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"),
		ApplicationName: b.String("applicationName"), RequestURL: b.String("requestUrl"),
		BeginTime: b.TimeRange("beginTime"), Duration: b.Int("duration"), ResultCode: b.Int("resultCode"),
	}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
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

func (h *Handler) errorLogPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &ErrorLogPageReq{
		Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"),
		ApplicationName: b.String("applicationName"), RequestURL: b.String("requestUrl"),
		ExceptionTime: b.TimeRange("exceptionTime"), ProcessStatus: b.Int("processStatus"),
	}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetErrorLogPage(c.Request.Context(), scope, req)
	web.Respond(c, resp, err)
}
