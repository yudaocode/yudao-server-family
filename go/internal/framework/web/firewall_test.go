package web

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
)

// TestFirewallRejectsLikeTomcatAndSpring Tomcat 的编码斜杠与 StrictHttpFirewall 的默认拒绝项（e2e
// test_infra_file.FileUploadTest.test_download_errors、test_file_content.FileUploadDownloadTest.test_download_paths，Java 9be291b8）：
// HTTP 400、空响应体、不进入路由；查询串不检查。
func TestFirewallRejectsLikeTomcatAndSpring(t *testing.T) {
	router := gin.New()
	router.Use(Firewall())
	router.NoRoute(func(c *gin.Context) { c.String(http.StatusOK, "routed") })
	for _, target := range []string{
		"/admin-api/infra/file/1/get/..%2Fx.png", "/admin-api/infra/file/1/get/a%2fx.png",
		"/admin-api/infra/file/1/get/a/./x.png", "/admin-api/infra/file/1/get/a/../x.png", "/admin-api//system/user/page",
		"/admin-api/infra/file/1/get/a/.", "/admin-api/infra/file/1/get/a/..", "/admin-api/x;jsessionid=1", "/a%3Bb",
		"/a%2E%2E/b", "/a%5Cb", "/a%25b", "/a%00b", "/a%0Ab", "/a%0db", "/a%E2%80%A8b",
	} {
		recorder := httptest.NewRecorder()
		router.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, target, nil))
		if recorder.Code != http.StatusBadRequest || recorder.Body.Len() != 0 {
			t.Errorf("%s: %d %q，应为 400 空响应体", target, recorder.Code, recorder.Body.String())
		}
	}
	for _, target := range []string{
		"/admin-api/infra/file/1/get/a/x.png", "/admin-api/infra/file/1/get/%E4%B8%AD.png", "/admin-api/x?a=..%2F;b=//",
		"/admin-api/infra/file/1/get/a+b.png", "/admin-api/infra/file/1/get/.hidden/x.png", "/admin-api/infra/file/1/get/C:/x.png",
	} {
		recorder := httptest.NewRecorder()
		router.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, target, nil))
		if recorder.Body.String() != "routed" {
			t.Errorf("%s 不应拒绝: %d", target, recorder.Code)
		}
	}
}
