package file

import (
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"

	"yudao-server-family/go/internal/framework/web"
)

const upperHex = "0123456789ABCDEF"

// encodeURLPathSegment Spring UriUtils#encodePathSegment（UTF-8）：路径段允许的字符（RFC 3986 pchar：字母数字、
// `-._~`、`!$&'()*+,;=`、`:`、`@`）原样保留，其余按 UTF-8 字节写成大写的 %XX。
func encodeURLPathSegment(segment string) string {
	var builder strings.Builder
	for _, b := range []byte(strings.ToValidUTF8(segment, "�")) {
		if isPathSegmentChar(b) {
			builder.WriteByte(b)
			continue
		}
		builder.WriteByte('%')
		builder.WriteByte(upperHex[b>>4])
		builder.WriteByte(upperHex[b&0xF])
	}
	return builder.String()
}

func isPathSegmentChar(b byte) bool {
	switch {
	case b >= 'a' && b <= 'z', b >= 'A' && b <= 'Z', b >= '0' && b <= '9':
		return true
	}
	return strings.IndexByte("-._~!$&'()*+,;=:@", b) >= 0
}

// encodeURLPath HttpUtils#encodeUrlPath：按 `/` 切段（保留空段），逐段编码后再用 `/` 拼回。
func encodeURLPath(path string) string {
	if path == "" {
		return path
	}
	segments := strings.Split(path, "/")
	for i, segment := range segments {
		segments[i] = encodeURLPathSegment(segment)
	}
	return strings.Join(segments, "/")
}

var errIllegalEscape = errors.New("URL 路径里的 % 转义不合法")

// errFileURLParse 登记的文件 URL 无法解析（按系统异常）：固定文案，不带 url.Parse 错误里的原 URL——前端直传后登记的
// 地址可能带预签名查询串或用户信息，系统异常会写进应用日志与 API 错误日志。
var errFileURLParse = errors.New("文件 URL 无法解析")

// decodeURLPath HttpUtils#decodeUrlPath：`+` 保持字面（先换成 %2B），其余按 java.net.URLDecoder（UTF-8）解码。
// `%` 之后不足两个字符或不是十六进制时报错（Java IllegalArgumentException，按系统异常）；连续的 %XX 合成字节后按
// UTF-8 解码，非法序列按 Java 解码器换成 U+FFFD。
func decodeURLPath(path string) (string, error) {
	if path == "" {
		return path, nil
	}
	var builder strings.Builder
	for i := 0; i < len(path); {
		if path[i] != '%' {
			builder.WriteByte(path[i])
			i++
			continue
		}
		var bytes []byte
		for i+2 < len(path) && path[i] == '%' {
			high, okHigh := hexValue(path[i+1])
			low, okLow := hexValue(path[i+2])
			if !okHigh || !okLow {
				return "", errIllegalEscape
			}
			bytes = append(bytes, high<<4|low)
			i += 3
		}
		if i < len(path) && path[i] == '%' {
			return "", errIllegalEscape
		}
		builder.WriteString(web.JavaUTF8(bytes))
	}
	return builder.String(), nil
}

func hexValue(c byte) (byte, bool) {
	switch {
	case c >= '0' && c <= '9':
		return c - '0', true
	case c >= 'a' && c <= 'f':
		return c - 'a' + 10, true
	case c >= 'A' && c <= 'F':
		return c - 'A' + 10, true
	}
	return 0, false
}

// removeURLPathQueryAndFragment HttpUtils#removeUrlPathQueryAndFragment：从第一个 `?`，或在它之前出现的第一个 `#` 处截断。
func removeURLPathQueryAndFragment(path string) string {
	end := len(path)
	if index := strings.IndexByte(path, '?'); index >= 0 {
		end = index
	}
	if index := strings.IndexByte(path, '#'); index >= 0 && index < end {
		end = index
	}
	return path[:end]
}

// removeURLQuery HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则按 hutool UrlBuilder 重新拼出
// `协议://主机[:端口]路径`：协议转小写，用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面）再按路径段编码。
// 没有协议的相对地址 Java 退回 `new File(url).toURI()`（拼上进程的工作目录），这里同样拼工作目录后按 file 协议输出。
func removeURLQuery(raw string) (string, error) {
	if !strings.Contains(raw, "?") {
		return raw, nil
	}
	parsed, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return "", errFileURLParse
	}
	if parsed.Scheme == "" {
		dir, err := os.Getwd()
		if err != nil {
			return "", err
		}
		return "file:" + rebuildPath(filepath.Join(dir, raw)), nil
	}
	path := parsed.EscapedPath()
	if parsed.Opaque != "" {
		path = "/" + parsed.Opaque
	}
	var builder strings.Builder
	builder.WriteString(strings.ToLower(parsed.Scheme))
	builder.WriteString(":")
	if parsed.Host != "" || parsed.Opaque == "" {
		builder.WriteString("//")
		builder.WriteString(parsed.Host)
	}
	builder.WriteString(rebuildPath(path))
	return builder.String(), nil
}

// rebuildPath hutool UrlPath：按 `/` 切段（保留空段与结尾的 `/`），每段解码后按路径段编码。解码失败的段原样保留。
func rebuildPath(path string) string {
	segments := strings.Split(path, "/")
	for i, segment := range segments {
		decoded, err := decodeURLPath(segment)
		if err != nil || !utf8.ValidString(decoded) {
			continue
		}
		segments[i] = encodeURLPathSegment(decoded)
	}
	return strings.Join(segments, "/")
}
