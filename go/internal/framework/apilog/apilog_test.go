package apilog

import (
	"context"
	"strings"
	"sync"
	"testing"
	"unicode/utf16"
	"unicode/utf8"
)

// heldWriter 记下写入的记录；release 关闭之前写入协程阻塞，模拟积压时排在队列里的记录。
type heldWriter struct {
	release chan struct{}
	mu      sync.Mutex
	access  []AccessLog
	errors  []ErrorLog
}

func (w *heldWriter) CreateAccessLog(_ context.Context, log AccessLog) error {
	<-w.release
	w.mu.Lock()
	defer w.mu.Unlock()
	w.access = append(w.access, log)
	return nil
}

func (w *heldWriter) CreateErrorLog(_ context.Context, log ErrorLog) error {
	<-w.release
	w.mu.Lock()
	defer w.mu.Unlock()
	w.errors = append(w.errors, log)
	return nil
}

// TestDispatcherQueuesBoundedRecords 入队的记录已按服务层规则截断（request_params 8000、result_msg 512 个 UTF-16 码元），
// 不截断的列只保留到刚好超出列宽：排队时不持有大段原文，写库时超宽的列照样失败（与 Java 一致）。
func TestDispatcherQueuesBoundedRecords(t *testing.T) {
	writer := &heldWriter{release: make(chan struct{})}
	dispatcher := NewDispatcher(writer)
	huge := strings.Repeat("x", 1<<20)
	params := strings.Repeat("中", 1<<20)
	dispatcher.SubmitAccess(AccessLog{
		RequestMethod: huge, RequestURL: huge, RequestParams: &params, UserIP: huge, UserAgent: strings.Repeat("😀", 1<<18),
		ResultMsg: huge,
	})
	dispatcher.SubmitError(ErrorLog{
		RequestMethod: "GET", RequestURL: "/admin-api/a", RequestParams: huge, UserIP: "127.0.0.1", UserAgent: "ua",
		ExceptionName: huge, ExceptionMessage: strings.Repeat("中", 1<<16), ExceptionRootCauseMessage: "short",
		ExceptionClassName: huge, ExceptionFileName: "a.go", ExceptionMethodName: huge,
	})
	close(writer.release)
	dispatcher.Close(context.Background())

	if len(writer.access) != 1 || len(writer.errors) != 1 {
		t.Fatalf("写入 %d 条访问日志、%d 条错误日志", len(writer.access), len(writer.errors))
	}
	access := writer.access[0]
	units := func(text string) int { return len(utf16.Encode([]rune(text))) }
	if units(*access.RequestParams) != RequestParamsMaxLength || !strings.HasSuffix(*access.RequestParams, "...") {
		t.Errorf("request_params %d 个码元", units(*access.RequestParams))
	}
	if units(access.ResultMsg) != ResultMsgMaxLength {
		t.Errorf("result_msg %d 个码元", units(access.ResultMsg))
	}
	for name, got := range map[string][2]int{
		"request_method": {utf8.RuneCountInString(access.RequestMethod), 17},
		"request_url":    {utf8.RuneCountInString(access.RequestURL), 256},
		"user_ip":        {utf8.RuneCountInString(access.UserIP), 51},
		"user_agent":     {utf8.RuneCountInString(access.UserAgent), 513},
	} {
		if got[0] != got[1] {
			t.Errorf("%s 保留 %d 个字符，期望 %d（列宽加一，写库仍超宽）", name, got[0], got[1])
		}
	}

	failed := writer.errors[0]
	if units(failed.RequestParams) != RequestParamsMaxLength {
		t.Errorf("错误日志 request_params %d 个码元", units(failed.RequestParams))
	}
	if utf8.RuneCountInString(failed.ExceptionName) != 129 || utf8.RuneCountInString(failed.ExceptionClassName) != 513 ||
		utf8.RuneCountInString(failed.ExceptionMethodName) != 513 {
		t.Errorf("异常列: %d %d %d", utf8.RuneCountInString(failed.ExceptionName),
			utf8.RuneCountInString(failed.ExceptionClassName), utf8.RuneCountInString(failed.ExceptionMethodName))
	}
	if n := len(failed.ExceptionMessage); n <= textColumnBytes || n > textColumnBytes+utf8.UTFMax || !utf8.ValidString(failed.ExceptionMessage) {
		t.Errorf("exception_message 保留 %d 字节", n)
	}
	// 没超宽的值原样保留
	if failed.RequestMethod != "GET" || failed.RequestURL != "/admin-api/a" || failed.UserIP != "127.0.0.1" ||
		failed.UserAgent != "ua" || failed.ExceptionRootCauseMessage != "short" || failed.ExceptionFileName != "a.go" {
		t.Errorf("短值被改动: %+v", failed)
	}
}

// TestConfigWriteRoutesDropValue 参数配置的创建与修改在 Java 注解之外再删 value（有意差异），其它路由不受影响。
func TestConfigWriteRoutesDropValue(t *testing.T) {
	for _, item := range []struct{ method, path string }{
		{"POST", "/admin-api/infra/config/create"}, {"PUT", "/admin-api/infra/config/update"},
	} {
		route, ok := LookupRoute(item.method, item.path)
		if !ok || len(route.SanitizeKeys) != 1 || route.SanitizeKeys[0] != "value" || route.Name == "" {
			t.Fatalf("%s %s: %+v", item.method, item.path, route)
		}
		got := AccessRequestParams(NewParamMap(nil), []byte(`{"key":"k","value":"v","nested":{"value":1}}`), route.SanitizeKeys)
		if got != `{"query":null,"body":"{\"key\":\"k\",\"nested\":{}}"}` {
			t.Errorf("%s: %s", item.path, got)
		}
	}
	if route, _ := LookupRoute("GET", "/admin-api/infra/config/get"); len(route.SanitizeKeys) != 0 {
		t.Errorf("查询接口不应多删: %+v", route)
	}
	again, _ := LookupRoute("POST", "/admin-api/infra/config/create")
	if len(again.SanitizeKeys) != 1 {
		t.Errorf("多次查找后键重复: %+v", again)
	}
}

type customPanic struct{ code int }

// TestPanicExceptionNonError 非 error 的 panic 值：异常名是完整类型名，消息与根因都用类型简称（与 rootCause 一致）。
func TestPanicExceptionNonError(t *testing.T) {
	var got Exception
	func() {
		defer func() { got = PanicException(recover()) }()
		panic(&customPanic{code: 7})
	}()
	if got.Name != "*apilog.customPanic" || got.Message != "customPanic: &{7}" || got.RootCauseMessage != "customPanic: &{7}" {
		t.Errorf("%q %q %q", got.Name, got.Message, got.RootCauseMessage)
	}
}
