package web

import (
	"net/netip"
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
//   - jar：须含 `!/`，`!/` 之前的部分本身是合法 URL；mailto：不再检查；
//   - 其余：协议后以 `//` 开头（不是 `////`）时取到下一个 `/` 或 `?` 为 authority：含多个 `@` 时不解析主机；
//     `[` 开头须有 `]`（下标大于 2）且中间是 IPv6 地址，`]` 之后只能是 `:端口`；端口按 Integer.parseInt
//     （可带正负号、Unicode 十进制数字），为空时是 -1，小于 -1 不合法。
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
		return true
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
	host := authority
	if at := strings.IndexByte(authority, '@'); at >= 0 {
		if at != strings.LastIndexByte(authority, '@') {
			return true
		}
		host = authority[at+1:]
	}
	port := ""
	if strings.HasPrefix(host, "[") {
		end := strings.IndexByte(host, ']')
		if end <= 2 {
			return false
		}
		if addr, err := netip.ParseAddr(host[1:end]); err != nil || !addr.Is6() {
			return false
		}
		tail := host[end+1:]
		if tail != "" {
			if tail[0] != ':' {
				return false
			}
			port = tail[1:]
		}
	} else if index := strings.IndexByte(host, ':'); index >= 0 {
		port = host[index+1:]
	}
	if port == "" {
		return true
	}
	value, ok := parseJavaInt(port, 32)
	return ok && value >= -1
}
