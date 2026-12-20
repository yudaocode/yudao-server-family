// Package exception 对应 Java yudao-common 的 ErrorCode、ServiceException 与 GlobalErrorCodeConstants。
//
// 业务错误带 Java 的错误码和文案，由 framework/web 统一转成 HTTP 200 + {code, data, msg} 响应。
package exception

import (
	"fmt"
	"strings"
)

// ErrorCode 错误码，数值与文案与 Java ErrorCode 一致。
type ErrorCode struct {
	Code int
	Msg  string
}

// 全局错误码，取值见 Java GlobalErrorCodeConstants，只列出已用到的项。
var (
	BadRequest          = ErrorCode{400, "请求参数不正确"}
	Unauthorized        = ErrorCode{401, "账号未登录"}
	Forbidden           = ErrorCode{403, "没有该操作权限"}
	NotFound            = ErrorCode{404, "请求未找到"}
	MethodNotAllowed    = ErrorCode{405, "请求方法不正确"}
	TooManyRequests     = ErrorCode{429, "请求过于频繁，请稍后重试"}
	InternalServerError = ErrorCode{500, "系统异常"}
	NotImplemented      = ErrorCode{501, "功能未实现/未开启"}
	RepeatedRequests    = ErrorCode{900, "重复请求，请稍后重试"}
)

// ServiceError 业务异常，对应 Java ServiceException：响应原样返回 Code 与 Msg。
type ServiceError struct {
	Code int
	Msg  string
}

func (e *ServiceError) Error() string {
	return fmt.Sprintf("[%d] %s", e.Code, e.Msg)
}

// New 按错误码构造业务异常，文案里的 {} 依次替换为参数（Java ServiceExceptionUtil.exception）。
func New(code ErrorCode, args ...any) *ServiceError {
	return &ServiceError{Code: code.Code, Msg: format(code.Msg, args...)}
}

// Of 指定数值和文案，对应 Java ServiceExceptionUtil.exception0。
func Of(code int, msg string) *ServiceError {
	return &ServiceError{Code: code, Msg: msg}
}

// InvalidParam 校验失败：请求参数不正确:{message}。
func InvalidParam(message string) *ServiceError {
	return Of(BadRequest.Code, "请求参数不正确:"+message)
}

// MissingParam 对应 MissingServletRequestParameterException：请求参数缺失:{name}。
func MissingParam(name string) *ServiceError {
	return Of(BadRequest.Code, "请求参数缺失:"+name)
}

// TypeMismatch 对应 HttpMessageNotReadableException 的类型错误分支：请求参数类型错误[:{detail}]。
func TypeMismatch(detail string) *ServiceError {
	if detail == "" {
		return Of(BadRequest.Code, "请求参数类型错误")
	}
	return Of(BadRequest.Code, "请求参数类型错误:"+detail)
}

func format(pattern string, args ...any) string {
	if len(args) == 0 {
		return pattern
	}
	var b strings.Builder
	rest := pattern
	for _, arg := range args {
		index := strings.Index(rest, "{}")
		if index < 0 {
			break
		}
		b.WriteString(rest[:index])
		fmt.Fprint(&b, arg)
		rest = rest[index+2:]
	}
	b.WriteString(rest)
	return b.String()
}
