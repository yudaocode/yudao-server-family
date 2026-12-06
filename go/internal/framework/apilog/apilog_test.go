package apilog

import (
	"context"
	"slices"
	"strings"
	"sync"
	"testing"
	"unicode/utf16"
	"unicode/utf8"
	"unsafe"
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

// boundCases 列宽 3 字符（varchar）或 6 字节（text）下的原值与期望：超出部分只有空白（空格与 \t\n\v\f\r）时留前缀
// （MySQL 截掉并照写），有其它字符时留前缀加第一个非空白字符（MySQL 拒绝）。mysql_width_test.go 用同一组样本在真实
// MySQL 上核对。
var boundCases = []struct{ raw, chars, bytes string }{
	{"", "", ""},
	{"abc", "abc", "abc"},
	{"abc ", "abc", "abc "},
	{"abc   ", "abc", "abc   "},
	{"abcdef ", "abcd", "abcdef"},
	{"abc x", "abcx", "abc x"},
	{"abc\t", "abc", "abc\t"},
	{"abc \t\n\v\f\r ", "abc", "abc \t\n"},
	{"abcdef\t\n\v\f\r", "abcd", "abcdef"},
	{"abc \tx", "abcx", "abc \tx"},
	{"abcdef\r\nx", "abcd", "abcdefx"},
	{"abc\x1f", "abc\x1f", "abc\x1f"},
	{"abcdef\x00", "abcd", "abcdef\x00"},
	{"abc\u0085", "abc\u0085", "abc\u0085"},
	{"abc\u00a0", "abc\u00a0", "abc\u00a0"},
	{"abcdef\u3000", "abcd", "abcdef\u3000"},
	{"abcdef   x", "abcd", "abcdefx"},
	{"中文字 ", "中文字", "中文字"},
	{"中文字😀", "中文字😀", "中文字"},
	{"ab中文", "ab中文", "ab中文"},
	{"abcd中", "abcd", "abcd中"},
	{"abcde中", "abcd", "abcde中"},
	// 多字节字符恰好写满列宽、超出部分只有空白
	{"中文  ", "中文 ", "中文"},
	{"中文\t\n", "中文\t", "中文"},
	// U+1680、U+FEFF 不是 MySQL 认的空白
	{"abc\u1680", "abc\u1680", "abc\u1680"},
	{"abcdef\u1680", "abcd", "abcdef\u1680"},
	{"abc\ufeff", "abc\ufeff", "abc\ufeff"},
	{"abcdef \ufeff", "abcd", "abcdef\ufeff"},
	// 无效 UTF-8：原值与有界副本在 MySQL 上同样被拒（Incorrect string value）
	{"ab\xff", "ab\xff", "ab\xff"},
	{"abc   \xff", "abc\xff", "abc   \xff"},
	{"abcdef\xff", "abcd", "abcdef\xff"},
	// 边界上是独立的续字节或不完整的多字节序列：留在超出部分，不退回去把前一个合法字符当作超出的字符
	{"abcdef\x80", "abcd", "abcdef\x80"},
	{"abcdef\x80  ", "abcd", "abcdef\x80"},
	{"abcde\x80\x80", "abcd", "abcde\x80\x80"},
	{"abcd\x80\x80\x80 ", "abcd", "abcd\x80\x80\x80"},
	{"abcde\xe4\x80 ", "abcd", "abcde\xe4\x80"},
	// 合法的四字节字符跨过边界时仍退到它的起点；恰好写满时其后的续字节不能让边界退回字符起点
	{"abc\xf0\x9f\x98\x80\x80", "abc\xf0\x9f\x98\x80", "abc\xf0\x9f\x98\x80"},
	{"ab\xf0\x9f\x98\x80\x80", "ab\xf0\x9f\x98\x80\x80", "ab\xf0\x9f\x98\x80\x80"},
}

// TestBoundKeepsMySQLOutcome 有界副本与原值在 MySQL 上的写入结果相同（写入的值相同，或者同样超宽被拒）。
func TestBoundKeepsMySQLOutcome(t *testing.T) {
	for _, item := range boundCases {
		if got := boundChars(item.raw, 3); got != item.chars {
			t.Errorf("boundChars(%q, 3) = %q，期望 %q", item.raw, got, item.chars)
		}
		if got := boundBytes(item.raw, 6); got != item.bytes {
			t.Errorf("boundBytes(%q, 6) = %q，期望 %q", item.raw, got, item.bytes)
		}
	}
}

// TestBoundedDetachesStrings 入队的记录不与请求里的原文共用底层内存：即使值没超宽（例如 URI 是长请求行的子串）。
func TestBoundedDetachesStrings(t *testing.T) {
	line := "/admin-api/a?" + strings.Repeat("q", 1<<16)
	path := line[:len("/admin-api/a")]
	header := strings.Repeat("u", 1<<16)
	message := strings.Repeat("m", 1<<17)
	params := "{}"
	shares := func(part, whole string) bool {
		if part == "" {
			return false
		}
		start := uintptr(unsafe.Pointer(unsafe.StringData(whole)))
		at := uintptr(unsafe.Pointer(unsafe.StringData(part)))
		return at >= start && at < start+uintptr(len(whole))
	}
	access := AccessLog{RequestMethod: line[:3], RequestURL: path, RequestParams: &params, UserIP: line[1:10],
		UserAgent: header, ResultMsg: line[:20], TraceID: line[:5]}.bounded()
	for name, value := range map[string]string{"method": access.RequestMethod, "url": access.RequestURL, "ip": access.UserIP,
		"result": access.ResultMsg, "trace": access.TraceID} {
		if shares(value, line) {
			t.Errorf("访问日志 %s 仍指向原请求行", name)
		}
	}
	if shares(access.UserAgent, header) {
		t.Error("访问日志 user_agent 仍指向原请求头")
	}
	failed := ErrorLog{RequestURL: path, RequestParams: line[:30], UserAgent: header[:10], ExceptionMessage: message,
		ExceptionRootCauseMessage: message[:10], ExceptionStackTrace: message[:3000], ExceptionName: line[:4]}.bounded()
	for name, pair := range map[string][2]string{
		"url": {failed.RequestURL, line}, "params": {failed.RequestParams, line}, "ua": {failed.UserAgent, header},
		"message": {failed.ExceptionMessage, message}, "root": {failed.ExceptionRootCauseMessage, message},
		"stack": {failed.ExceptionStackTrace, message}, "name": {failed.ExceptionName, line},
	} {
		if shares(pair[0], pair[1]) {
			t.Errorf("错误日志 %s 仍指向原文", name)
		}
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

// TestSocialAndOAuth2RoutesDropSecrets 社交授权码与 state、客户端密钥、批量删除的令牌、短信验证码不进 API 日志（有意差异）。
func TestSocialAndOAuth2RoutesDropSecrets(t *testing.T) {
	for _, item := range []struct {
		method, path string
		keys         []string
	}{
		{"POST", "/admin-api/system/auth/login", []string{"socialCode", "socialState"}},
		{"POST", "/admin-api/system/auth/social-login", []string{"code", "state"}},
		{"POST", "/admin-api/system/social-user/bind", []string{"code", "state"}},
		{"POST", "/admin-api/system/social-client/create", []string{"clientSecret"}},
		{"PUT", "/admin-api/system/social-client/update", []string{"clientSecret"}},
		{"POST", "/admin-api/system/oauth2-client/create", []string{"secret"}},
		{"PUT", "/admin-api/system/oauth2-client/update", []string{"secret"}},
		{"DELETE", "/admin-api/system/oauth2-token/delete-list", []string{"accessTokens"}},
		{"POST", "/admin-api/system/auth/sms-login", []string{"code"}},
		{"POST", "/admin-api/system/auth/reset-password", []string{"code"}},
	} {
		route, ok := LookupRoute(item.method, item.path)
		if !ok {
			t.Fatalf("%s %s 不在 Java 路由表", item.method, item.path)
		}
		for _, key := range item.keys {
			if !slices.Contains(route.SanitizeKeys, key) {
				t.Errorf("%s %s 缺少 %s：%v", item.method, item.path, key, route.SanitizeKeys)
			}
		}
		// 过滤器提前结束、还没有匹配处理器时同样删除
		got := FamilySanitizeKeys(item.method, "", item.path)
		for _, key := range item.keys {
			if !slices.Contains(got, key) {
				t.Errorf("未匹配路由时 %s 缺少 %s：%v", item.path, key, got)
			}
		}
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
