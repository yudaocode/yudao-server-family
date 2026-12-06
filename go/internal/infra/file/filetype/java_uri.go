package filetype

import (
	"net/netip"
	"strings"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"
)

// 本文件移植 java.net.URI（JDK 17，RFC 2396 + RFC 2732 变体）的解析，只保留 Tika 用到的结果：
// MimeTypes.detect 会先 `new URI(resourceName)`，成功时取 scheme 与解码后的 path 的最后一段作为文件名，
// 失败（URISyntaxException）时直接用原字符串。因此「含空格、反斜杠、%、# 的名字」的行为与普通路径不同。

// uriResult 是一次成功解析的结果。
type uriResult struct {
	scheme    string
	hasScheme bool
	path      string // 已按 UTF-8 解码的 path（getPath）
	hasPath   bool   // 不透明 URI（如 `a:b.png`）没有 path
}

const (
	uriMark       = "-_.!~*'()"
	uriReserved   = ";/?:@&=+$,[]"
	uriDashDot    = "-."
	uriPChar      = ":@&=+$,"
	uriUserInfo   = ";:&=+$,"
	uriRegName    = "$,;:@&=+"
	uriServerOnly = ":@[]"
)

// uriCharSet 描述一个字符集：基础字符串，加上是否允许 %XX 转义与非 ASCII 的「other」字符。
type uriCharSet struct {
	chars   string
	escaped bool
}

var (
	uriSetURIC     = uriCharSet{uriReserved + uriMark, true}
	uriSetPath     = uriCharSet{uriPChar + uriMark + ";/", true}
	uriSetRegName  = uriCharSet{uriRegName + uriMark, true}
	uriSetUserInfo = uriCharSet{uriUserInfo + uriMark, true}
	uriSetServer   = uriCharSet{uriUserInfo + uriMark + uriDashDot + uriServerOnly, true}
	// 带 `]` 的 IPv6 字面量允许 `%` 作为 scope id 的分隔符
	uriSetServerPercent = uriCharSet{uriUserInfo + uriMark + uriDashDot + uriServerOnly + "%", true}
	uriSetScheme        = uriCharSet{"+-.", false}
)

func isASCIIAlphaNum(c uint16) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
}

func isHexUnit(c uint16) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

func (s uriCharSet) matches(c uint16) bool {
	if c < 128 && (isASCIIAlphaNum(c) || strings.IndexByte(s.chars, byte(c)) >= 0) {
		return true
	}
	return false
}

// uriParser 对应 java.net.URI.Parser，输入按 UTF-16 码元处理。
type uriParser struct {
	in []uint16
}

func (p *uriParser) at(start, end int, c uint16) bool {
	return start < end && p.in[start] == c
}

// scanEscape 对应 Parser.scanEscape：返回转义序列结束位置；`%` 后不是两位十六进制时 URI 非法。
func (p *uriParser) scanEscape(start, n int, first uint16) (int, bool) {
	if first == '%' {
		if start+3 <= n && isHexUnit(p.in[start+1]) && isHexUnit(p.in[start+2]) {
			return start + 3, true
		}
		return start, false
	}
	if first > 128 && !isJavaSpaceChar(first) && !isISOControl(first) {
		return start + 1, true
	}
	return start, true
}

func isJavaSpaceChar(c uint16) bool {
	return unicode.In(rune(c), unicode.Zs, unicode.Zl, unicode.Zp)
}

func isISOControl(c uint16) bool {
	return c <= 0x1F || (c >= 0x7F && c <= 0x9F)
}

// scanSet 对应 Parser.scan(start, n, lowMask, highMask)：返回第一个不属于字符集的位置。
// 遇到非法转义（`%` 后没有两位十六进制）时返回 ok=false。
func (p *uriParser) scanSet(start, n int, set uriCharSet) (int, bool) {
	i := start
	for i < n {
		c := p.in[i]
		if set.matches(c) {
			i++
			continue
		}
		if set.escaped {
			q, ok := p.scanEscape(i, n, c)
			if !ok {
				return i, false
			}
			if q > i {
				i = q
				continue
			}
		}
		break
	}
	return i, true
}

// checkChars 对应 Parser.checkChars：区间内全部字符属于字符集。
func (p *uriParser) checkChars(start, end int, set uriCharSet) bool {
	q, ok := p.scanSet(start, end, set)
	return ok && q >= end
}

// scanStop 对应 Parser.scan(start, end, stop)：扫到 stop 中任一字符或结尾。
func (p *uriParser) scanStop(start, end int, stop string) int {
	i := start
	for i < end {
		if c := p.in[i]; c < 128 && strings.IndexByte(stop, byte(c)) >= 0 {
			break
		}
		i++
	}
	return i
}

// parseURI 对应 `new URI(s)`，成功返回解析结果；URISyntaxException 的情形返回 ok=false。
func parseURI(s string) (res uriResult, ok bool) {
	p := &uriParser{in: utf16.Encode([]rune(s))}
	n := len(p.in)

	// scan(0, n, "/?#", ":")：先遇到 / ? # 返回 -1，遇到 : 停下
	colon := 0
	for colon < n {
		c := p.in[colon]
		if c == '/' || c == '?' || c == '#' {
			colon = -1
			break
		}
		if c == ':' {
			break
		}
		colon++
	}
	pos := 0
	if colon >= 0 && p.at(colon, n, ':') {
		if colon == 0 {
			return res, false
		}
		first := p.in[0]
		if !((first >= 'a' && first <= 'z') || (first >= 'A' && first <= 'Z')) {
			return res, false
		}
		for _, c := range p.in[1:colon] {
			if !isASCIIAlphaNum(c) && !(c < 128 && strings.IndexByte(uriSetScheme.chars, byte(c)) >= 0) {
				return res, false
			}
		}
		res.scheme = string(utf16.Decode(p.in[:colon]))
		res.hasScheme = true
		pos = colon + 1
		if p.at(pos, n, '/') {
			var okh bool
			pos, okh = p.parseHierarchical(pos, n, &res)
			if !okh {
				return res, false
			}
		} else {
			// 不透明 URI：scheme-specific part 必须非空，且没有 path
			q := p.scanStop(pos, n, "#")
			if q <= pos || !p.checkChars(pos, q, uriSetURIC) {
				return res, false
			}
			pos = q
		}
	} else {
		var okh bool
		pos, okh = p.parseHierarchical(0, n, &res)
		if !okh {
			return res, false
		}
	}
	if p.at(pos, n, '#') {
		if !p.checkChars(pos+1, n, uriSetURIC) {
			return res, false
		}
		pos = n
	}
	if pos < n {
		return res, false
	}
	return res, true
}

// parseHierarchical 对应 Parser.parseHierarchical：`[//authority]path[?query]`。
func (p *uriParser) parseHierarchical(start, n int, res *uriResult) (int, bool) {
	pos := start
	if p.at(pos, n, '/') && p.at(pos+1, n, '/') {
		pos += 2
		q := p.scanStop(pos, n, "/?#")
		switch {
		case q > pos:
			if !p.parseAuthority(pos, q) {
				return pos, false
			}
			pos = q
		case q < n:
			// 允许空 authority 后跟非空 path、query 或 fragment
		default:
			return pos, false
		}
	}
	q := p.scanStop(pos, n, "?#")
	if !p.checkChars(pos, q, uriSetPath) {
		return pos, false
	}
	res.path = decodeURIPath(p.in[pos:q])
	res.hasPath = true
	pos = q
	if p.at(pos, n, '?') {
		pos++
		q = p.scanStop(pos, n, "#")
		if !p.checkChars(pos, q, uriSetURIC) {
			return pos, false
		}
		pos = q
	}
	return pos, true
}

// parseAuthority 对应 Parser.parseAuthority：authority 既可以是 server 也可以是 registry 形式，
// 只要字符合法且（含 `[` 时）IPv6 字面量正确即可。
func (p *uriParser) parseAuthority(start, n int) bool {
	serverSet := uriSetServer
	for i := start; i < n; i++ {
		if p.in[i] == ']' {
			serverSet = uriSetServerPercent
			break
		}
	}
	q, ok := p.scanSet(start, n, serverSet)
	serverChars := ok && q == n
	q, ok = p.scanSet(start, n, uriSetRegName)
	regChars := ok && q == n
	if regChars {
		return true
	}
	if !serverChars {
		return false
	}
	return validBracketServer(string(utf16.Decode(p.in[start:n])))
}

// validBracketServer 校验含 IPv6 字面量的 server 形式：`[userinfo@][ipv6][:port]`。
func validBracketServer(auth string) bool {
	if at := strings.LastIndexByte(auth, '@'); at >= 0 {
		auth = auth[at+1:]
	}
	if !strings.HasPrefix(auth, "[") {
		return false
	}
	end := strings.IndexByte(auth, ']')
	if end < 2 {
		return false
	}
	host := auth[1:end]
	if pct := strings.IndexByte(host, '%'); pct >= 0 {
		if pct+1 == len(host) {
			return false
		}
		host = host[:pct]
	}
	if a, err := netip.ParseAddr(host); err != nil || !a.Is6() {
		return false
	}
	rest := auth[end+1:]
	if rest == "" {
		return true
	}
	if rest[0] != ':' {
		return false
	}
	for _, c := range rest[1:] {
		if c < '0' || c > '9' {
			return false
		}
	}
	return true
}

// decodeURIPath 对应 URI.decode：把 %XX 按 UTF-8 解码，非法序列换成 U+FFFD。
func decodeURIPath(u []uint16) string {
	s := string(utf16.Decode(u))
	if !strings.Contains(s, "%") {
		return s
	}
	var b strings.Builder
	for i := 0; i < len(s); {
		if s[i] != '%' {
			r, size := utf8.DecodeRuneInString(s[i:])
			b.WriteRune(r)
			i += size
			continue
		}
		var raw []byte
		for i+2 < len(s) && s[i] == '%' {
			raw = append(raw, hexByte(s[i+1])<<4|hexByte(s[i+2]))
			i += 3
		}
		for len(raw) > 0 {
			r, size := utf8.DecodeRune(raw)
			b.WriteRune(r)
			raw = raw[size:]
		}
	}
	return b.String()
}

func hexByte(c byte) byte {
	switch {
	case c >= '0' && c <= '9':
		return c - '0'
	case c >= 'a' && c <= 'f':
		return c - 'a' + 10
	default:
		return c - 'A' + 10
	}
}
