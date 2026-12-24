package web

import (
	"cmp"
	"net/http"
	"net/netip"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/gin-gonic/gin"
)

// firewallRejectedFragments 原始请求 URI（不含查询串）里出现即拒绝的片段，不区分大小写：
//   - `%2f`：Tomcat 默认 encodedSolidusHandling=reject，在进入任何过滤器之前返回 400；
//   - 其余为 Spring Security StrictHttpFirewall 的默认拒绝项：分号（含编码）、编码的 `.`、编码的反斜杠、编码的 `%`、
//     NUL、换行与回车、U+2028/U+2029 行分隔符（编码形式）。
var firewallRejectedFragments = []string{
	"%2f", ";", "%3b", "%2e", "%5c", "%25", "%00", "%0a", "%0d", "%e2%80%a8", "%e2%80%a9",
}

// firewallUnencoded 路径与查询串里必须编码的可打印字符（Tomcat HttpParser）。
const firewallUnencoded = "\"#<>[\\]^`{|}"

// Firewall 对应 Tomcat 连接器与 Spring Security StrictHttpFirewall 对请求方法和 URI 的检查：命中时直接返回 HTTP 400、空响应体，
// 不进入路由。检查项（Java 9be291b8 的依赖实跑：testdata/firewall_java_probe.tsv，只比较状态）：
//   - 方法不是 DELETE、GET、HEAD、OPTIONS、PATCH、POST、PUT，区分大小写；CONNECT 是 501；
//   - 请求目标以 `/` 开头，或是 http、https 的绝对形式（只取路径）；
//   - firewallRejectedFragments 里的片段；
//   - 路径不是规范形式：含 `//`、`/./`、`/../`，或以 `/.`、`/..` 结尾（StrictHttpFirewall#isNormalized）；
//   - 路径解码后不是 UTF-8（不完整的百分号编码由 net/http 先返回 400）；
//   - 路径或查询串里有未编码的 firewallUnencoded、控制字符或非 ASCII 字节。
//
// 只查方法与 URI，不查请求头与参数名（StrictHttpFirewall 另有这两项，默认规则只拒绝控制字符，Go 的 net/http 已先拒绝请求头里的
// 控制字符）。Java 的 ApiAccessLogFilter 排在 Spring Security 之前，被防火墙拒绝的非编码斜杠请求可能写一条访问日志；
// Go 放在 API 日志之前，不写（go/AGENTS.md 第 13 节）。
func Firewall() gin.HandlerFunc {
	return func(c *gin.Context) {
		if c.Request.Method == http.MethodConnect {
			c.AbortWithStatus(http.StatusNotImplemented)
			return
		}
		if firewallRejects(c.Request) {
			c.AbortWithStatus(http.StatusBadRequest)
			return
		}
		c.Next()
	}
}

// WithServerOptions 应答 `OPTIONS *`：空响应体，Allow 列出服务器支持的方法；状态为 200，主机写法不合法时为 400，同样带 Allow。
// Tomcat 在连接器里直接应答（CoyoteAdapter#postParseRequest），不进入任何过滤器，所以放在最外层，不带 CORS 响应头、不写访问日志。
// 要同时设置 http.Server.DisableGeneralOptionsHandler，否则 net/http 先应答，不带 Allow。
func WithServerOptions(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodOptions && r.RequestURI == "*" {
			w.Header().Set("Allow", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
			if !validHost(r.Host) {
				w.WriteHeader(http.StatusBadRequest)
			}
			return
		}
		next.ServeHTTP(w, r)
	})
}

// hostPattern 主机与端口：域名每段以字母、数字开头和结尾，末尾可以有句点（IPv4 也符合）；IPv6 写在方括号里；端口可以为空。
var hostPattern = regexp.MustCompile(`^(?:[0-9A-Za-z]+(?:-+[0-9A-Za-z]+)*(?:\.[0-9A-Za-z]+(?:-+[0-9A-Za-z]+)*)*\.?|\[([0-9A-Fa-f:.]+)\])(?::([0-9]*))?$`)

// WithHostCheck 主机写法不合法时返回 400（Java 9be291b8 的依赖实跑：testdata/firewall_java_host.tsv）。响应体为空，Tomcat 返回的是
// 它的 HTML 错误页。Tomcat 在连接器里检查（AbstractProcessor#parseHost），早于所有过滤器，所以放在路由之外，不带 CORS 响应头、
// 不写访问日志；CONNECT 不论主机都是 501，仍由 Firewall 应答；`OPTIONS *` 见 WithServerOptions。缺少、重复的 Host 和含有不允许的
// 字符的 Host 由 net/http 先返回 400，这时 `OPTIONS *` 也没有 Allow。
func WithHostCheck(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect && !validHost(r.Host) {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// validHost 与 Tomcat 相同，允许空的 Host；端口按 int 读取，不限 65535。
func validHost(host string) bool {
	if host == "" {
		return true
	}
	if rest, ok := strings.CutPrefix(host, "["); ok && !strings.Contains(rest, "]") {
		return validUnclosedIPv6(rest)
	}
	match := hostPattern.FindStringSubmatch(host)
	if match == nil {
		return false
	}
	if match[1] != "" {
		if addr, err := netip.ParseAddr(match[1]); err != nil || !addr.Is6() {
			return false
		}
	}
	if match[2] == "" {
		return true
	}
	_, err := strconv.ParseInt(match[2], 10, 32)
	return err == nil
}

// validUnclosedIPv6 缺右方括号的 IPv6，rest 是左方括号之后的部分。Tomcat 读到 IPv4 尾段后改按 IPv4 读（HttpParser#readHostIPv4），
// 遇到冒号或超过 255 的数就停下，不再检查右方括号：正好四段时冒号后面不能再有内容；否则退回按域名加端口检查整个尾段。
// 读到末尾还没有停下的不合法。
func validUnclosedIPv6(rest string) bool {
	dot := strings.IndexByte(rest, '.')
	start := strings.LastIndexByte(rest[:max(dot, 0)], ':') + 1
	// netip 把 % 之后的内容当作 zone，Tomcat 不接受 %
	if addr, err := netip.ParseAddr(rest[:start] + "0.0.0.0"); err != nil || !addr.Is6() || addr.Zone() != "" {
		return false
	}
	// 读到第一个句点之前还是按 IPv6 的一段检查
	if _, err := strconv.ParseUint(rest[start:dot], 16, 16); err != nil {
		return false
	}
	tail := rest[start:]
	octet, count := -1, 1
	for i, char := range []byte(tail) {
		switch {
		case char >= '0' && char <= '9' && octet != 0:
			if octet = max(octet, 0)*10 + int(char-'0'); octet > 255 {
				return validHost(tail)
			}
		case char == '.' && octet >= 0:
			octet, count = -1, count+1
		case char == ':' && count == 4 && octet >= 0:
			return i == len(tail)-1
		case char == ':':
			return validHost(tail)
		default:
			return false
		}
	}
	return false
}

func firewallRejects(r *http.Request) bool {
	switch r.Method {
	case http.MethodDelete, http.MethodGet, http.MethodHead, http.MethodOptions, http.MethodPatch, http.MethodPost, http.MethodPut:
	default:
		return true
	}
	switch r.URL.Scheme {
	case "":
		if !strings.HasPrefix(r.URL.Path, "/") {
			return true
		}
	case "http", "https":
		if r.URL.Host == "" {
			return true
		}
	default:
		return true
	}
	// 请求行里的原始路径：RawPath 为空时与 EscapedPath 相同；绝对形式的请求目标也只取路径
	uri := cmp.Or(r.URL.RawPath, r.URL.EscapedPath())
	if strings.ContainsFunc(uri+r.URL.RawQuery, mustEncode) || !utf8.ValidString(r.URL.Path) {
		return true
	}
	lower := strings.ToLower(uri)
	for _, fragment := range firewallRejectedFragments {
		if strings.Contains(lower, fragment) {
			return true
		}
	}
	return !isNormalizedPath(uri)
}

func mustEncode(char rune) bool {
	return char < 0x20 || char >= 0x7f || strings.ContainsRune(firewallUnencoded, char)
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
