package web

import (
	"net/netip"
	"strconv"
	"strings"
)

// ValidURL Hibernate @URL：空串通过，否则须能按 java.net.URL 解析（见 javaURLValid）。供不经 Validate 的校验使用，
// 例如 ValidationUtils#validate 对文件存储配置的校验。
func ValidURL(value string) bool {
	return value == "" || javaURLValid(value)
}

// javaURLValid 判断 `new java.net.URL(spec)` 是否成功（Hibernate @URL 的 URLValidator 先这样解析，失败即不通过）。
// 只覆盖 JDK 内置协议与 URLStreamHandler#parseURL 的出错分支，样例见 output/go/spring-probe/result-url.log：
//   - 去掉首尾 <= U+0020 的字符与可选的 `url:` 前缀；`#` 之后是片段，不参与解析；
//   - 协议是第一个 `/` 之前、`:` 之前的部分（字母开头，其后字母、数字、`+`、`-`、`.`），不区分大小写，
//     须为 http、https、ftp、file、jar、mailto、jrt 之一；
//   - jar：须含 `!/`，`!/` 之前的部分本身是合法 URL；mailto：不能为空白；
//   - 其余：协议后以 `//` 开头（不是 `////`）时取到下一个 `/` 或 `?` 为 authority：含多个 `@` 时不解析主机；
//     `[` 开头须有 `]`（下标大于 2）且中间是 IPv6 地址，`]` 之后只能是 `:端口`；端口按 Integer.parseInt
//     （可带正负号、Unicode 十进制数字），为空时是 -1，小于 -1 不合法。主机的字符见 javaIllegalInHost。
func javaURLValid(spec string) bool {
	spec = strings.TrimFunc(spec, func(r rune) bool { return r <= ' ' })
	if len(spec) >= 4 && strings.EqualFold(spec[:4], "url:") {
		spec = spec[4:]
	}
	if index := strings.IndexByte(spec, '#'); index >= 0 {
		spec = spec[:index]
	}
	colon := strings.IndexAny(spec, ":/")
	if colon < 0 || spec[colon] != ':' || !javaValidProtocol(spec[:colon]) {
		return false
	}
	rest := spec[colon+1:]
	switch strings.ToLower(spec[:colon]) {
	case "http", "https", "ftp", "file", "jrt":
		return javaAuthorityValid(rest)
	case "jar":
		index := strings.Index(spec, "!/")
		return index >= 0 && javaURLValid(spec[colon+1:index])
	case "mailto":
		return strings.TrimFunc(rest, javaWhitespace) != ""
	}
	return false
}

func javaValidProtocol(protocol string) bool {
	if protocol == "" {
		return false
	}
	for i, r := range protocol {
		letter := r < 0x80 && ('a' <= r|0x20 && r|0x20 <= 'z')
		if i == 0 && !letter {
			return false
		}
		if !letter && !('0' <= r && r <= '9') && r != '.' && r != '+' && r != '-' {
			return false
		}
	}
	return true
}

func javaAuthorityValid(rest string) bool {
	if index := strings.IndexByte(rest, '?'); index >= 0 {
		rest = rest[:index]
	}
	if strings.HasPrefix(rest, "////") || !strings.HasPrefix(rest, "//") {
		return true
	}
	authority := rest[2:]
	if index := strings.IndexByte(authority, '/'); index >= 0 {
		authority = authority[:index]
	}
	_, _, ok := javaHostPort(authority)
	return ok
}

// javaHostPort 从 authority 拆出主机与端口（没有写端口时为 -1），去掉用户信息。含多个 `@` 时主机为空。
func javaHostPort(authority string) (host string, port int64, ok bool) {
	host = authority
	if at := strings.IndexByte(authority, '@'); at >= 0 {
		if at != strings.LastIndexByte(authority, '@') {
			return "", -1, true
		}
		host = authority[at+1:]
	}
	text := ""
	if strings.HasPrefix(host, "[") {
		end := strings.IndexByte(host, ']')
		if end <= 2 {
			return "", 0, false
		}
		if addr, err := netip.ParseAddr(host[1:end]); err != nil || !addr.Is6() {
			return "", 0, false
		}
		tail := host[end+1:]
		if tail != "" && tail[0] != ':' {
			return "", 0, false
		}
		host, text = host[:end+1], strings.TrimPrefix(tail, ":")
	} else {
		host, text, _ = strings.Cut(host, ":")
	}
	if strings.ContainsFunc(host, javaIllegalInHost) {
		return "", 0, false
	}
	if text == "" {
		return host, -1, true
	}
	value, ok := parseJavaInt(text, 32)
	return host, value, ok && value >= -1
}

// javaIllegalInHost JDK IPAddressUtil#checkHostString：ASCII 控制字符，以及规范化后含 `/`、`?`、`#`、`@`、`:` 的字符。
func javaIllegalInHost(r rune) bool {
	return r < ' ' || r == 0x7f ||
		strings.ContainsRune("\u2047\u2048\u2049\u2100\u2101\u2105\u2106\u2a74\ufe55\ufe56\ufe5f\ufe6b\uff03\uff0f\uff1a\uff1f\uff20", r)
}

// SplitURL 按 java.net.URL 解析 spec，拆成 `协议:[//主机[:端口]]`（协议转小写，去掉用户信息）与路径（原文，不含查询串与
// 片段）；`new java.net.URL(spec)` 不成功时 ok 为 false。
func SplitURL(spec string) (prefix, path string, ok bool) {
	if !javaURLValid(spec) {
		return "", "", false
	}
	spec = strings.TrimFunc(spec, func(r rune) bool { return r <= ' ' })
	if strings.EqualFold(spec[:4], "url:") {
		spec = spec[4:]
	}
	spec, _, _ = strings.Cut(spec, "#")
	scheme, rest, _ := strings.Cut(spec, ":")
	prefix = strings.ToLower(scheme) + ":"
	if prefix == "mailto:" {
		if index := strings.LastIndexByte(rest, '?'); index >= 0 {
			rest = rest[:index]
		}
		return prefix, rest, true
	}
	rest, _, _ = strings.Cut(rest, "?")
	if strings.HasPrefix(rest, "////") || !strings.HasPrefix(rest, "//") {
		return prefix, rest, true
	}
	authority, path := rest[2:], ""
	if index := strings.IndexByte(authority, '/'); index >= 0 {
		authority, path = authority[:index], authority[index:]
	}
	host, port, _ := javaHostPort(authority)
	if port >= 0 {
		host += ":" + strconv.FormatInt(port, 10)
	}
	if host != "" {
		prefix += "//" + host
	}
	return prefix, path, true
}
