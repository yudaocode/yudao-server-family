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

//go:embed testdata/firewall_java_host.tsv
var hostSamples string

// startFirewallServer 启动真实的 net/http 服务，返回按字节发送请求的函数。
func startFirewallServer(t *testing.T) func(method string, target, host []byte) (*http.Response, error) {
	router := gin.New()
	router.Use(Firewall())
	router.NoRoute(func(c *gin.Context) { c.String(http.StatusOK, "routed") })
	server := httptest.NewUnstartedServer(WithServerOptions(WithHostCheck(router)))
	server.Config.DisableGeneralOptionsHandler = true
	server.Start()
	t.Cleanup(server.Close)
	return func(method string, target, host []byte) (*http.Response, error) {
		conn, err := net.Dial("tcp", server.Listener.Addr().String())
		if err != nil {
			return nil, err
		}
		defer func() { _ = conn.Close() }()
		if _, err := fmt.Fprintf(conn, "%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n", method, target, host); err != nil {
			return nil, err
		}
		response, err := http.ReadResponse(bufio.NewReader(conn), nil)
		if err != nil {
			return nil, err
		}
		return response, response.Body.Close()
	}
}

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
	send := startFirewallServer(t)
	for line := range strings.Lines(firewallSamples) {
		fields := strings.Split(strings.TrimSpace(line), "\t")
		target, err := hex.DecodeString(fields[1])
		if err != nil {
			t.Fatal(err)
		}
		response, err := send(fields[0], target, []byte("localhost"))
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

// TestHostMatchesJava 重放 Java 9be291b8 的 Tomcat 实跑过的 Host 头写法：主机里的每个字节、域名、IPv4、IPv6 与端口的边界，
// 以及其它请求方法和地址写法。比较状态；200 响应和地址为 `*` 的请求另比较 Allow。
func TestHostMatchesJava(t *testing.T) {
	send := startFirewallServer(t)
	for line := range strings.Lines(hostSamples) {
		fields := strings.Split(strings.TrimRight(line, "\r\n"), "\t")
		target, targetErr := hex.DecodeString(fields[1])
		host, hostErr := hex.DecodeString(fields[2])
		if targetErr != nil || hostErr != nil {
			t.Fatal(targetErr, hostErr)
		}
		response, err := send(fields[0], target, host)
		if err != nil {
			t.Fatalf("%s %q Host %q：%v", fields[0], target, host, err)
		}
		want, allow := fields[3], strings.Join(fields[4:], "")
		if string(target) == "http://[::1.2.3.4:/p/ab" { // 地址里缺右方括号，net/http 先返回 400，Java 为 200
			want = "400"
		}
		if strconv.Itoa(response.StatusCode) != want {
			t.Errorf("%s %q Host %q：%d，Java 为 %s", fields[0], target, host, response.StatusCode, want)
		}
		if string(host) == "a{b" && string(target) == "*" { // net/http 先返回 400，没有 Allow
			allow = ""
		}
		if got := response.Header.Get("Allow"); (response.StatusCode == http.StatusOK || string(target) == "*") && got != allow {
			t.Errorf("%s %q Host %q：Allow %q，Java 为 %q", fields[0], target, host, got, allow)
		}
	}
}
