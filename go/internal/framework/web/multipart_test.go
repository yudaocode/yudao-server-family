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
