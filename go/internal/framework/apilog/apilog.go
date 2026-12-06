// Package apilog API 访问日志与 API 错误日志的记录，对应 Java ApiAccessLogFilter、GlobalExceptionHandler#createExceptionLog
// 与 @ApiAccessLog。本包不依赖 Gin：web 包在请求结束（访问日志）或系统异常时（错误日志）组装记录，交给 Dispatcher
// 在请求之外异步写入；写入由 infra 的日志服务实现 Writer（Java ApiAccessLogCommonApi、ApiErrorLogCommonApi 的
// @Async 方法）。写入失败只记日志，不影响请求。
package apilog

import (
	"context"
	"log/slog"
	"sync"
	"time"
	"unicode/utf8"
)

// ApplicationName spring.application.name。
const ApplicationName = "yudao-server"

// AccessLog infra_api_access_log 的一行（ApiAccessLogCreateReqDTO）。
type AccessLog struct {
	TraceID         string
	UserID          int64
	UserType        int
	ApplicationName string
	RequestMethod   string
	RequestURL      string
	// RequestParams 为 nil 时不写（@ApiAccessLog(requestEnable = false)），列为 NULL。
	RequestParams *string
	UserIP        string
	UserAgent     string
	// OperateModule、OperateName、OperateType 没有匹配到处理器时为 nil（列为 NULL 与默认值 0）。
	OperateModule *string
	OperateName   *string
	OperateType   *int
	BeginTime     time.Time
	EndTime       time.Time
	Duration      int
	ResultCode    int
	ResultMsg     string
	// TenantID 写入时的租户：请求的租户编号（与路由是否忽略租户无关），没有时为 0（列默认值）。
	TenantID int64
}

// ErrorLog infra_api_error_log 的一行（ApiErrorLogCreateReqDTO）。
type ErrorLog struct {
	TraceID                   string
	UserID                    int64
	UserType                  int
	ApplicationName           string
	RequestMethod             string
	RequestURL                string
	RequestParams             string
	UserIP                    string
	UserAgent                 string
	ExceptionTime             time.Time
	ExceptionName             string
	ExceptionMessage          string
	ExceptionRootCauseMessage string
	ExceptionStackTrace       string
	ExceptionClassName        string
	ExceptionFileName         string
	ExceptionMethodName       string
	ExceptionLineNumber       int
	// Operator 发生异常时的登录用户（写 creator、updater），匿名时为 nil。
	Operator *int64
	TenantID int64
}

// Writer 写入日志，由 infra 的 API 日志服务实现。收到的记录已在入队前按服务层规则截断（bounded），原样写入。
type Writer interface {
	CreateAccessLog(ctx context.Context, log AccessLog) error
	CreateErrorLog(ctx context.Context, log ErrorLog) error
}

// Dispatcher 在请求之外写日志：有界队列加固定数量的写入协程。Java 用 Spring 默认的异步线程池（8 个核心线程、
// 无界队列）；这里队列满时丢弃并记一条警告，避免日志写入拖垮请求，见 go/AGENTS.md 第 13 节。
type Dispatcher struct {
	writer Writer
	queue  chan func(context.Context)
	wait   sync.WaitGroup
	once   sync.Once
	closed chan struct{}
	mu     sync.RWMutex
	done   bool
}

const (
	dispatcherWorkers = 8
	dispatcherQueue   = 10_000
)

// NewDispatcher 启动写入协程。writer 为 nil 时返回 nil（不记录）。
func NewDispatcher(writer Writer) *Dispatcher {
	if writer == nil {
		return nil
	}
	d := &Dispatcher{writer: writer, queue: make(chan func(context.Context), dispatcherQueue), closed: make(chan struct{})}
	for i := 0; i < dispatcherWorkers; i++ {
		d.wait.Add(1)
		go d.run()
	}
	return d
}

func (d *Dispatcher) run() {
	defer d.wait.Done()
	for task := range d.queue {
		task(context.Background())
	}
}

func (d *Dispatcher) submit(kind, url string, task func(context.Context)) {
	if d == nil {
		return
	}
	d.mu.RLock()
	defer d.mu.RUnlock()
	if d.done {
		return
	}
	select {
	case d.queue <- task:
	default:
		slog.Warn("API 日志写入队列已满，丢弃一条", "kind", kind, "url", url)
	}
}

// 服务层截断的长度（ApiAccessLogDO、ApiErrorLogDO 的 REQUEST_PARAMS_MAX_LENGTH、RESULT_MSG_MAX_LENGTH），按 UTF-16 码元。
const (
	RequestParamsMaxLength = 8000
	ResultMsgMaxLength     = 512
)

// 不截断的列的宽度（varchar 按字符，text 按字节）。超出时写库失败、这条丢失（与 Java 一致）；入队前只保留到
// 「刚好超出」，不改变落库结果，又让排队的记录不持有请求头里的大段原文。
const (
	requestMethodWidth = 16
	requestURLWidth    = 255
	userIPWidth        = 50
	userAgentWidth     = 512
	exceptionNameWidth = 128
	locationWidth      = 512
	textColumnBytes    = 65535
)

// bounded 入队前完成 ApiAccessLogServiceImpl#createApiAccessLog 的截断（request_params 8000、result_msg 512），
// 其余列只保留到超出列宽，排队的记录大小有上限。
func (log AccessLog) bounded() AccessLog {
	if log.RequestParams != nil {
		params := MaxLength(*log.RequestParams, RequestParamsMaxLength)
		log.RequestParams = &params
	}
	log.ResultMsg = MaxLength(log.ResultMsg, ResultMsgMaxLength)
	log.RequestMethod = overflowChars(log.RequestMethod, requestMethodWidth)
	log.RequestURL = overflowChars(log.RequestURL, requestURLWidth)
	log.UserIP = overflowChars(log.UserIP, userIPWidth)
	log.UserAgent = overflowChars(log.UserAgent, userAgentWidth)
	return log
}

// bounded 入队前完成 ApiErrorLogServiceImpl#createApiErrorLog 的截断（request_params 8000），其余列只保留到超出列宽。
// 栈已在生成时截到 3000 个字符。
func (log ErrorLog) bounded() ErrorLog {
	log.RequestParams = MaxLength(log.RequestParams, RequestParamsMaxLength)
	log.RequestMethod = overflowChars(log.RequestMethod, requestMethodWidth)
	log.RequestURL = overflowChars(log.RequestURL, requestURLWidth)
	log.UserIP = overflowChars(log.UserIP, userIPWidth)
	log.UserAgent = overflowChars(log.UserAgent, userAgentWidth)
	log.ExceptionName = overflowChars(log.ExceptionName, exceptionNameWidth)
	log.ExceptionClassName = overflowChars(log.ExceptionClassName, locationWidth)
	log.ExceptionFileName = overflowChars(log.ExceptionFileName, locationWidth)
	log.ExceptionMethodName = overflowChars(log.ExceptionMethodName, locationWidth)
	log.ExceptionMessage = overflowBytes(log.ExceptionMessage, textColumnBytes)
	log.ExceptionRootCauseMessage = overflowBytes(log.ExceptionRootCauseMessage, textColumnBytes)
	return log
}

// overflowChars 超过 width 个字符（MySQL varchar 按字符计）时只留前 width+1 个，仍然超宽。
func overflowChars(text string, width int) string {
	count := 0
	for i := range text {
		if count == width+1 {
			return text[:i]
		}
		count++
	}
	return text
}

// overflowBytes 超过 limit 字节（MySQL text）时只留到刚超过 limit 的完整字符，仍然超长。
func overflowBytes(text string, limit int) string {
	if len(text) <= limit {
		return text
	}
	end := limit + 1
	for end < len(text) && !utf8.RuneStart(text[end]) {
		end++
	}
	return text[:end]
}

// SubmitAccess 异步写访问日志（ApiAccessLogCommonApi#createApiAccessLogAsync）：入队的是已截断的记录。
func (d *Dispatcher) SubmitAccess(log AccessLog) {
	log = log.bounded()
	d.submit("access", log.RequestURL, func(ctx context.Context) {
		if err := d.writer.CreateAccessLog(ctx, log); err != nil {
			slog.Error("写入 API 访问日志失败", "method", log.RequestMethod, "url", log.RequestURL, "error", err)
		}
	})
}

// SubmitError 异步写错误日志（ApiErrorLogCommonApi#createApiErrorLogAsync）：入队的是已截断的记录。
func (d *Dispatcher) SubmitError(log ErrorLog) {
	log = log.bounded()
	d.submit("error", log.RequestURL, func(ctx context.Context) {
		if err := d.writer.CreateErrorLog(ctx, log); err != nil {
			slog.Error("写入 API 错误日志失败", "method", log.RequestMethod, "url", log.RequestURL, "error", err)
		}
	})
}

// Close 停止接收新日志，等待队列写完或 ctx 结束。
func (d *Dispatcher) Close(ctx context.Context) {
	if d == nil {
		return
	}
	d.once.Do(func() {
		d.mu.Lock()
		d.done = true
		close(d.queue)
		d.mu.Unlock()
		go func() {
			d.wait.Wait()
			close(d.closed)
		}()
	})
	select {
	case <-d.closed:
	case <-ctx.Done():
		slog.Warn("停止时 API 日志没有写完", "pending", len(d.queue))
	}
}
