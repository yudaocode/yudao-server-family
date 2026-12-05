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
