package web

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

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
	part(`Content-Disposition: form-data; name="a"; filename`, "file")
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
	if len(form.files) != 1 || form.files[0].field != "a" || form.files[0].filename != "" {
		t.Fatalf("文件 %+v", form.files)
	}

	// 再多一个合法部件就超过上限
	over := strings.TrimSuffix(body.String(), "--b--\r\n") + "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n"
	if form := parseRaw(t, over, 0); form.err == nil {
		t.Fatal("合法部件超过上限应失败")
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
