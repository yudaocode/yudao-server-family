package web

import (
	"bufio"
	_ "embed"
	"encoding/hex"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

// TestFirewallRejectsLikeTomcatAndSpring Tomcat 的编码斜杠与 StrictHttpFirewall 的默认拒绝项（e2e
// test_infra_file.FileUploadTest.test_download_errors、test_file_content.FileUploadDownloadTest.test_download_paths，Java 9be291b8）：
// HTTP 400、空响应体、不进入路由；查询串里的这些片段不检查。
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

//go:embed testdata/firewall_java_probe.tsv
var firewallSamples string

// TestFirewallMatchesJava 按字节重放 Java 9be291b8 的 Tomcat 与 Spring Security 实跑过的请求（testdata/FirewallProbe.java 生成），
// 经真实的 net/http 服务比较状态与 200 响应的 Allow：路径与查询串里每个字节的原样和编码写法、非法 UTF-8、规范路径、请求方法、
// 绝对形式的主机与用户信息。
func TestFirewallMatchesJava(t *testing.T) {
	// net/http 在进入处理器之前就定下的差异（go/AGENTS.md 第 13 节），值是 Go 的状态
	differences := map[string]int{
		"http://other/p/ab":             http.StatusOK,
		"http://localhost:80/p/ab":      http.StatusOK,
		"http://user@other/p/ab":        http.StatusOK,
		"http://us%zzer@localhost/p/ab": http.StatusBadRequest,
		"http://us%4@localhost/p/ab":    http.StatusBadRequest,
		"*?q=1":                         http.StatusBadRequest,
	}
	router := gin.New()
	router.Use(Firewall())
	router.NoRoute(func(c *gin.Context) { c.String(http.StatusOK, "routed") })
	server := httptest.NewUnstartedServer(WithServerOptions(router))
	server.Config.DisableGeneralOptionsHandler = true
	server.Start()
	defer server.Close()
	send := func(method string, target []byte) (*http.Response, error) {
		conn, err := net.Dial("tcp", server.Listener.Addr().String())
		if err != nil {
			return nil, err
		}
		defer func() { _ = conn.Close() }()
		if _, err := fmt.Fprintf(conn, "%s %s HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n", method, target); err != nil {
			return nil, err
		}
		response, err := http.ReadResponse(bufio.NewReader(conn), nil)
		if err != nil {
			return nil, err
		}
		return response, response.Body.Close()
	}
	for line := range strings.Lines(firewallSamples) {
		fields := strings.Split(strings.TrimSpace(line), "\t")
		target, err := hex.DecodeString(fields[1])
		if err != nil {
			t.Fatal(err)
		}
		response, err := send(fields[0], target)
		if err != nil {
			t.Fatalf("%s %q：%v", fields[0], target, err)
		}
		if status, ok := differences[string(target)]; ok {
			if response.StatusCode != status || strconv.Itoa(status) == fields[2] {
				t.Errorf("%s %q：%d，登记的差异为 %d，Java 为 %s", fields[0], target, response.StatusCode, status, fields[2])
			}
			continue
		}
		if strconv.Itoa(response.StatusCode) != fields[2] {
			t.Errorf("%s %q：%d，Java 为 %s", fields[0], target, response.StatusCode, fields[2])
		}
		if allow := strings.Join(fields[3:], ""); response.StatusCode == http.StatusOK && response.Header.Get("Allow") != allow {
			t.Errorf("%s %q：Allow %q，Java 为 %q", fields[0], target, response.Header.Get("Allow"), allow)
		}
	}
}
