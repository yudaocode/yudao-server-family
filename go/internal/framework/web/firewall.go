package web

import (
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"
)

// firewallRejectedFragments 原始请求 URI（不含查询串）里出现即拒绝的片段，不区分大小写：
//   - `%2f`：Tomcat 默认 encodedSolidusHandling=reject，在进入任何过滤器之前返回 400；
//   - 其余为 Spring Security StrictHttpFirewall 的默认拒绝项：分号（含编码）、编码的 `.`、反斜杠（含编码）、编码的 `%`、
//     NUL、换行与回车、U+2028/U+2029 行分隔符（编码形式）。
var firewallRejectedFragments = []string{
	"%2f", ";", "%3b", "%2e", "\\", "%5c", "%25", "%00", "%0a", "%0d", "%e2%80%a8", "%e2%80%a9",
}

// Firewall 对应 Tomcat 的编码斜杠拒绝与 Spring Security StrictHttpFirewall 对请求 URI 的检查：命中时直接返回 HTTP 400、
// 空响应体（HttpStatusRequestRejectedHandler#sendError(400)），不进入路由。检查项：
//   - firewallRejectedFragments 里的片段；
//   - 路径不是规范形式：含 `//`、`/./`、`/../`，或以 `/.`、`/..` 结尾（StrictHttpFirewall#isNormalized）；
//   - 不可打印的 ASCII 字符（0x00–0x1F、0x7F）。
//
// 只查 URI，不查请求头与参数名（StrictHttpFirewall 另有这两项，默认规则只拒绝控制字符，Go 的 net/http 已先拒绝请求头里的
// 控制字符）。Java 的 ApiAccessLogFilter 排在 Spring Security 之前，被防火墙拒绝的非编码斜杠请求可能写一条访问日志；
// Go 放在 API 日志之前，不写（go/AGENTS.md 第 13 节）。
func Firewall() gin.HandlerFunc {
	return func(c *gin.Context) {
		if firewallRejects(c.Request) {
			c.AbortWithStatus(http.StatusBadRequest)
			return
		}
		c.Next()
	}
}

func firewallRejects(r *http.Request) bool {
	// 原始路径（RawPath 合法时原样，否则按 Path 重新编码；绝对形式的请求目标也只取路径）
	uri := r.URL.EscapedPath()
	for i := 0; i < len(uri); i++ {
		if uri[i] < 0x20 || uri[i] == 0x7f {
			return true
		}
	}
	lower := strings.ToLower(uri)
	for _, fragment := range firewallRejectedFragments {
		if strings.Contains(lower, fragment) {
			return true
		}
	}
	return !isNormalizedPath(uri)
}

// isNormalizedPath StrictHttpFirewall#isNormalized：不含 `//`，也没有 `.`、`..` 段（`/./`、`/../`、结尾的 `/.`、`/..`）。
func isNormalizedPath(path string) bool {
	if strings.Contains(path, "//") {
		return false
	}
	for _, segment := range strings.Split(path, "/") {
		if segment == "." || segment == ".." {
			return false
		}
	}
	return true
}
