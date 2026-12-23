// Package web 承载 Gin 相关的跨业务能力：统一响应、请求绑定与校验、认证与租户守卫、CORS 与异常恢复。
//
// Gin 的类型只出现在本包和各功能的 handler.go 里；service 与 repo 只用 context.Context。
package web

import (
	"errors"
	"log/slog"
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/common/exception"
)

// CommonResult 对应 Java CommonResult。Java 的字段顺序是 code、msg、data，JSON 对象不要求顺序。
type CommonResult[T any] struct {
	Code int    `json:"code"`
	Data T      `json:"data"`
	Msg  string `json:"msg"`
}

// errorResult 错误响应的 data 恒为 null。
type errorResult struct {
	Code int    `json:"code"`
	Data any    `json:"data"`
	Msg  string `json:"msg"`
}

// WriteJSON 以 HTTP 200 输出 JSON（Content-Type: application/json）。
func WriteJSON(c *gin.Context, value any) {
	body, err := Marshal(value)
	if err != nil {
		slog.Error("序列化响应失败", "path", c.Request.URL.Path, "error", err)
		body, _ = Marshal(errorResult{Code: exception.InternalServerError.Code, Msg: exception.InternalServerError.Msg})
	}
	c.Data(http.StatusOK, "application/json", body)
}

// Success 成功响应：code 0，msg 为空串，空值照常输出 null。
func Success[T any](c *gin.Context, data T) {
	recordResult(c, 0, "")
	WriteJSON(c, CommonResult[T]{Code: 0, Data: data, Msg: ""})
}

// Fail 把错误转成响应：业务异常原样返回 code/msg，其它错误记日志与 API 错误日志后返回 500「系统异常」
// （对应 Java GlobalExceptionHandler#defaultExceptionHandler）。用于 Spring MVC 阶段（处理器、拦截器、
// checkMultipart、404/405）的错误：响应经 GlobalResponseBodyHandler，访问日志记下真实的结果码。
func Fail(c *gin.Context, err error) {
	fail(c, err, true)
}

// failFilter 过滤器阶段的错误（TokenAuthenticationFilter、Spring Security 的 401、TenantSecurityWebFilter）：
// Java 用 ServletUtils#writeJSON 直接写出，不经 GlobalResponseBodyHandler，访问日志的结果码为 0、提示为空串；
// 系统异常同样经 allExceptionHandler 写错误日志。
func failFilter(c *gin.Context, err error) {
	fail(c, err, false)
}

func fail(c *gin.Context, err error, mvc bool) {
	var service *exception.ServiceError
	if errors.As(err, &service) {
		if mvc {
			recordResult(c, service.Code, service.Msg)
		}
		WriteJSON(c, errorResult{Code: service.Code, Msg: service.Msg})
		c.Abort()
		return
	}
	// 日志只记路径，不带查询串（可能含令牌）
	slog.Error("系统异常", "method", c.Request.Method, "path", c.Request.URL.Path, "error", err)
	submitErrorLog(c, apilog.ErrorException(err, 2))
	if mvc {
		recordResult(c, exception.InternalServerError.Code, exception.InternalServerError.Msg)
	}
	WriteJSON(c, errorResult{Code: exception.InternalServerError.Code, Msg: exception.InternalServerError.Msg})
	c.Abort()
}

// FailCode 以错误码直接响应。
func FailCode(c *gin.Context, code exception.ErrorCode) {
	Fail(c, exception.New(code))
}

// Recovery 把意外的 panic 转成系统异常响应，并写 API 错误日志（Java 处理器抛出的异常经 GlobalExceptionHandler）。
func Recovery() gin.HandlerFunc {
	return func(c *gin.Context) {
		defer func() {
			if recovered := recover(); recovered != nil {
				if recovered == http.ErrAbortHandler {
					panic(recovered)
				}
				slog.Error("请求处理 panic", "method", c.Request.Method, "path", c.Request.URL.Path, "panic", recovered)
				if !c.Writer.Written() {
					submitErrorLog(c, apilog.PanicException(recovered))
					recordResult(c, exception.InternalServerError.Code, exception.InternalServerError.Msg)
					WriteJSON(c, errorResult{Code: exception.InternalServerError.Code, Msg: exception.InternalServerError.Msg})
				}
				c.Abort()
			}
		}()
		c.Next()
	}
}
