package web

import (
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"testing/iotest"

	"github.com/gin-gonic/gin"
)

// parseRaw 按原始 multipart 正文解析（boundary 固定为 b），contentLength 不为 0 时覆盖声明的长度。
func parseRaw(t *testing.T, body string, contentLength int64) *multipartForm {
	t.Helper()
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest(http.MethodPost, "/x", strings.NewReader(body))
	c.Request.Header.Set("Content-Type", "multipart/form-data; boundary=b")
	if contentLength != 0 {
		c.Request.ContentLength = contentLength
	}
	form := multipartFormOf(c)
	t.Cleanup(form.removeFiles)
	return form
}

// TestMultipartSkipsNonFormDataParts 只有合法的顶层表单部件（form-data 开头且带 name）是参数或文件：没有
// Content-Disposition、attachment、没有 name、嵌套 multipart/mixed 的部件跳过且不计部件数；不规范的头不会让请求失败。
func TestMultipartSkipsNonFormDataParts(t *testing.T) {
	var body strings.Builder
	part := func(headers, content string) {
		body.WriteString("--b\r\n" + headers + "\r\n\r\n" + content + "\r\n")
	}
	part("Content-Type: text/plain", "no-disposition")
	part(`Content-Disposition: attachment; name="skip"`, "attachment")
	part(`Content-Disposition: form-data; filename="nofield.txt"`, "no-name")
	part("Content-Disposition: form-data; name=\"nested\"\r\nContent-Type: multipart/mixed; boundary=c",
		"--c\r\nContent-Disposition: file; filename=\"n.txt\"\r\n\r\nnested\r\n--c--")
	part("Content-Disposition: form-data; name=token", "v")
	part(`Content-Disposition: form-data; name="q`, "w")
	part(`Content-Disposition: form-data; name="a"; filename=""`, "file")
	// 跳过的部件不计数：再放 multipartMaxParts-3 个字段，合法部件刚好到上限
	for i := 0; i < multipartMaxParts-3; i++ {
		part("Content-Disposition: form-data; name=f", "x")
	}
	body.WriteString("--b--\r\n")
	form := parseRaw(t, body.String(), 0)
	if form.err != nil {
		t.Fatalf("解析失败: %v", form.err)
	}
	if form.values.Get("token") != "v" || form.values.Get(`"q`) != "w" || len(form.values["f"]) != multipartMaxParts-3 ||
		len(form.values) != 3 {
		t.Fatalf("参数 %v", form.values)
	}
	if len(form.files) != 1 || form.files[0].field != "a" || form.files[0].filename == nil || *form.files[0].filename != "" {
		t.Fatalf("文件 %+v", form.files)
	}

	// 再多一个合法部件就超过上限
	over := strings.TrimSuffix(body.String(), "--b--\r\n") + "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n"
	if form := parseRaw(t, over, 0); form.err == nil {
		t.Fatal("合法部件超过上限应失败")
	}
}

// TestMultipartHeaderLimit 部件头含结尾空行最多 512 字节，对文件、文本和没有 name 的部件都生效（固定 Java 实跑：512 正常，
// 513、514 返回超限）。
func TestMultipartHeaderLimit(t *testing.T) {
	for _, disposition := range []string{`form-data; name="a"; filename="a.txt"`, `form-data; name="a"`, "form-data"} {
		for size, want := range map[int]error{512: nil, 513: errMultipartLimit, 514: errMultipartLimit} {
			header := "Content-Disposition: " + disposition + "\r\nX-Pad: "
			header += strings.Repeat("p", size-len(header)-len("\r\n\r\n")) + "\r\n\r\n"
			// 冒号后没有空格、有两个空格、折行：按原始字节计，总数相同
			for _, padding := range []string{"X-Pad:p", "X-Pad:  ", "X-Pad: p\r\n "} {
				raw := "Content-Disposition: " + disposition + "\r\n" + padding
				raw += strings.Repeat("p", size-len(raw)-len("\r\n\r\n")) + "\r\n\r\n"
				if form := parseRaw(t, "--b\r\n"+raw+"x\r\n--b--\r\n", 0); form.err != want {
					t.Errorf("%s %q 部件头 %d 字节: %v", disposition, padding, size, form.err)
				}
			}
			if form := parseRaw(t, "--b\r\n"+header+"x\r\n--b--\r\n", 0); form.err != want {
				t.Errorf("%s 部件头 %d 字节: %v", disposition, size, form.err)
			}
		}
	}
}

// TestPartHeaderMeter 各部件头的原始字节数与标准库返回的部件一一对应，与每次读到的字节数无关：前导、空内容、没有头的
// 部件、内容里像边界的文字、边界行的空白、整个请求只用 LF 换行。
func TestPartHeaderMeter(t *testing.T) {
	for name, c := range map[string]struct {
		body string
		want []int
	}{
		"普通":       {"--b\r\nA: 1\r\n\r\nx\r\n--b\r\nLonger:1\r\n\r\ny\r\n--b--\r\n", []int{8, 12}},
		"前导":       {"preamble\r\n--b\r\nA: 1\r\n\r\nx\r\n--b--\r\n", []int{8}},
		"空内容":      {"--b\r\nA: 1\r\n\r\n\r\n--b\r\nA: 12\r\n\r\n--b--\r\n", []int{8, 9}},
		"没有头":      {"--b\r\n\r\nx\r\n--b\r\nA: 1\r\n\r\nx\r\n--b--", []int{2, 8}},
		"内容里像边界":   {"--b\r\nA: 1\r\n\r\nx\r\n--bc\r\n\n--b\r\n\r\n--\r\n--b\r\nA: 12\r\n\r\nx\r\n--b--\r\n", []int{8, 9}},
		"边界行的空白":   {"--b \t\r\nA: 1\r\n\r\nx\r\n--b  \r\nA: 12\r\n\r\nx\r\n--b--\r\n", []int{8, 9}},
		"只用 LF 换行": {"--b\nA: 1\n\nx\n--b\nA: 12\n\nx\n--b--\n", []int{6, 7}},
	} {
		for _, reader := range []io.Reader{strings.NewReader(c.body), iotest.OneByteReader(strings.NewReader(c.body))} {
			meter := newPartHeaderMeter(reader, "b")
			parts := multipart.NewReader(meter, "b")
			count := 0
			for ; ; count++ {
				if _, err := parts.NextRawPart(); err == io.EOF {
					break
				} else if err != nil {
					t.Fatalf("%s: %v", name, err)
				}
				if len(meter.sizes) <= count {
					t.Fatalf("%s: 第 %d 个部件返回时还没有量完头", name, count+1)
				}
			}
			if count != len(c.want) || !slices.Equal(meter.sizes, c.want) {
				t.Errorf("%s: %d 个部件，头 %v，应为 %v", name, count, meter.sizes, c.want)
			}
		}
	}
}

// TestMultipartBoundaryMeterMismatch covers boundary spellings accepted by
// mime/multipart but previously missed by partHeaderMeter. Before the length
// guard in multipartForm.read, these inputs indexed meter.sizes past its end.
func TestMultipartBoundaryMeterMismatch(t *testing.T) {
	tempDir := t.TempDir()
	t.Setenv("TMPDIR", tempDir)
	cases := map[string]string{
		"LF 前导边界":   "preamble\n--b\r\nContent-Disposition: form-data; name=upload; filename=a.txt\r\n\r\ndata\r\n--b\r\nContent-Disposition: form-data; name=token\r\n\r\ntenant\r\n--b--\r\n",
		"边界后空白加 LF": "--b \nContent-Disposition: form-data; name=upload; filename=a.txt\n\ndata\n--b\nContent-Disposition: form-data; name=token\n\ntenant\n--b--\n",
	}
	for name, body := range cases {
		form := parseRaw(t, body, 0)
		if form.err == nil {
			t.Errorf("%s: 应拒绝无法量出部件头的请求", name)
		}
		if left, _ := filepath.Glob(filepath.Join(tempDir, "yudao-multipart-*")); len(left) > 0 {
			t.Errorf("%s: 临时文件没有删除: %v", name, left)
		}
	}
}

// TestMultipartSpringDisposition Tomcat 接受的部件再按 Spring ContentDisposition#parse 解析：裸参数（如只有
// `filename`）让整个请求失败；Tomcat 跳过的部件不检查；超限先于它报（Tomcat 读完全部部件之后 Spring 才解析）。
func TestMultipartSpringDisposition(t *testing.T) {
	bare := "--b\r\nContent-Disposition: form-data; name=\"a\"; filename\r\n\r\nfile\r\n"
	skipped := "--b\r\nContent-Disposition: attachment; name=\"a\"; foo\r\n\r\nx\r\n"
	field := "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n"
	if form := parseRaw(t, bare+field+"--b--\r\n", 0); form.err != errMultipartDisposition {
		t.Fatalf("裸参数: %v", form.err)
	}
	if form := parseRaw(t, skipped+field+"--b--\r\n", 0); form.err != nil || form.values.Get("f") != "x" {
		t.Fatalf("跳过的部件: %v %v", form.err, form.values)
	}
	over := bare + strings.Repeat(field, multipartMaxParts) + "--b--\r\n"
	if form := parseRaw(t, over, 0); form.err != errMultipartLimit {
		t.Fatalf("超限优先: %v", form.err)
	}
}

// TestMultipartContentType 按 `multipart/form-data` 前缀（不区分大小写）认定；参数不合法或缺 boundary 时失败，
// 不当普通请求；其它 multipart 类型不解析。
func TestMultipartContentType(t *testing.T) {
	valid := "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n"
	cases := []struct {
		contentType string
		parsed      bool
		err         error
	}{
		{"Multipart/Form-Data; boundary=b", true, nil},
		{"multipart/form-data", true, errMultipartBoundary},
		{"multipart/form-data; boundary=", true, errMultipartBoundary},
		{"multipart/form-data; boundary=b; boundary=c", true, errMultipartBoundary},
		{"multipart/form-data;; boundary", true, errMultipartBoundary},
		{"multipart/mixed; boundary=b", false, nil},
		{"text/plain; boundary=b", false, nil},
	}
	for _, item := range cases {
		c, _ := gin.CreateTestContext(httptest.NewRecorder())
		c.Request = httptest.NewRequest(http.MethodPost, "/x", strings.NewReader(valid))
		c.Request.Header.Set("Content-Type", item.contentType)
		form := multipartFormOf(c)
		if (form != nil) != item.parsed || form != nil && form.err != item.err {
			t.Errorf("%q: %+v", item.contentType, form)
		}
		if form != nil && form.err == nil && form.values.Get("f") != "x" {
			t.Errorf("%q: 参数 %v", item.contentType, form.values)
		}
	}
}

// TestMultipartFailureLogsNoRequestData 格式错误按固定分类记日志与响应，不带标准库错误里的请求头或正文原文。
func TestMultipartFailureLogsNoRequestData(t *testing.T) {
	var logs strings.Builder
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })
	router := newTestRouter(closureBackend())
	const secret = "SECRET-TOKEN-VALUE"
	bodies := []string{
		"--b\r\nContent-Disposition: form-data; name=f\r\n" + secret + "\r\n\r\nx\r\n--b--\r\n", // 畸形部件头
		"--b\r\nContent-Disposition: form-data; name=f\r\n\r\n" + secret,                        // 没有结尾分隔符
		"--b\r\nContent-Disposition: form-data; name=\"" + secret + "\"; " + secret + "\r\n\r\nx\r\n--b--\r\n",
	}
	for _, body := range bodies {
		recorder := serveBody(router, "POST", "/admin-api/system/form",
			map[string]string{"Content-Type": "multipart/form-data; boundary=b", "Authorization": "Bearer tenant"}, body)
		if recorder.Body.String() != `{"code":500,"data":null,"msg":"系统异常"}` {
			t.Errorf("响应 %s", recorder.Body.String())
		}
	}
	if strings.Contains(logs.String(), secret) || !strings.Contains(logs.String(), "multipart") {
		t.Fatalf("日志带了请求数据或没有分类：%s", logs.String())
	}
}

// TestMultipartFailureResponse DispatcherServlet#checkMultipart：解析失败在过滤器（401、租户守卫）之后、查找处理器
// （405、404）与切换租户校验之前报错；超限 400「上传文件过大，请调整后重试」，格式错误按系统异常；合法请求不变。
func TestMultipartFailureResponse(t *testing.T) {
	router := newTestRouter(closureBackend())
	const (
		tooLarge    = `{"code":400,"data":null,"msg":"上传文件过大，请调整后重试"}`
		systemError = `{"code":500,"data":null,"msg":"系统异常"}`
		crossTenant = `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`
	)
	var many strings.Builder
	for i := 0; i <= multipartMaxParts; i++ {
		many.WriteString("--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n")
	}
	many.WriteString("--b--\r\n")
	overLimit := many.String()
	malformed := "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx"
	valid := "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n"
	headers := func(pairs ...string) map[string]string {
		result := map[string]string{"Content-Type": "multipart/form-data; boundary=b"}
		for i := 0; i+1 < len(pairs); i += 2 {
			result[pairs[i]] = pairs[i+1]
		}
		return result
	}
	cases := []struct {
		name, method, path string
		headers            map[string]string
		body, want         string
	}{
		{"部件数超限", "POST", "/admin-api/system/form", headers("Authorization", "Bearer tenant"), overLimit, tooLarge},
		{"格式错误", "POST", "/admin-api/system/form", headers("Authorization", "Bearer tenant"), malformed, systemError},
		{"未登录先 401", "POST", "/admin-api/system/form", headers(), overLimit, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"跨租户先 403", "POST", "/admin-api/system/form", headers("Authorization", "Bearer tenant", "tenant-id", "1"), overLimit, crossTenant},
		{"免登录接口", "GET", "/admin-api/system/ignore", headers(), overLimit, tooLarge},
		{"先于 404", "POST", "/admin-api/system/none", headers("Authorization", "Bearer tenant"), overLimit, tooLarge},
		{"先于 405", "DELETE", "/admin-api/system/form", headers("Authorization", "Bearer tenant"), overLimit, tooLarge},
		{"先于切换租户校验", "POST", "/admin-api/system/form", headers("Authorization", "Bearer tenant", "visit-tenant-id", "1"), overLimit, tooLarge},
		{"合法请求照常", "POST", "/admin-api/system/form", headers("Authorization", "Bearer tenant"), valid, `{"code":0,"data":{"scope":"tenant(2)","visiting":false},"msg":""}`},
		{"合法请求照常 404", "POST", "/admin-api/system/none", headers("Authorization", "Bearer tenant"), valid, `{"code":404,"data":null,"msg":"请求地址不存在:admin-api/system/none"}`},
	}
	for _, c := range cases {
		recorder := serveBody(router, c.method, c.path, c.headers, c.body)
		if recorder.Body.String() != c.want {
			t.Errorf("%s: HTTP %d %s", c.name, recorder.Code, recorder.Body.String())
		}
	}
}

// TestMultipartDeclaredLength Tomcat FileItemIteratorImpl#init 按声明的长度预先拒绝超过整包上限的请求，
// 即使实际正文在上限之内；长度刚好等于上限照常解析。
func TestMultipartDeclaredLength(t *testing.T) {
	body := "--b\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\nv\r\n--b--\r\n"
	if form := parseRaw(t, body, multipartMaxRequestBytes+1); form.err == nil || len(form.values) != 0 {
		t.Fatalf("声明长度超限：err %v，参数 %v", form.err, form.values)
	}
	if form := parseRaw(t, body, multipartMaxRequestBytes); form.err != nil || form.values.Get("token") != "v" {
		t.Fatalf("声明长度等于上限：err %v，参数 %v", form.err, form.values)
	}
}
