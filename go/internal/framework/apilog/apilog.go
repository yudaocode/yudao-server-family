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
	// TenantID 写入时的租户：没有租户上下文或忽略租户时为 0（列默认值）。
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

// Writer 写入日志，由 infra 的 API 日志服务实现。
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

// SubmitAccess 异步写访问日志（ApiAccessLogCommonApi#createApiAccessLogAsync）。
func (d *Dispatcher) SubmitAccess(log AccessLog) {
	d.submit("access", log.RequestURL, func(ctx context.Context) {
		if err := d.writer.CreateAccessLog(ctx, log); err != nil {
			slog.Error("写入 API 访问日志失败", "method", log.RequestMethod, "url", log.RequestURL, "error", err)
		}
	})
}

// SubmitError 异步写错误日志（ApiErrorLogCommonApi#createApiErrorLogAsync）。
func (d *Dispatcher) SubmitError(log ErrorLog) {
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
