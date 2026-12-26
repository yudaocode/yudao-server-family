package file

import (
	"errors"
	"os"
	"path/filepath"
	"strings"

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

// errFileURLParse 登记的文件 URL 无法解析（按系统异常）：固定文案，不带原 URL——前端直传后登记的地址可能带预签名查询串
// 或用户信息，系统异常会写进应用日志与 API 错误日志。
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
// `协议://主机[:端口]路径`：协议转小写，用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面，不完整的 `%` 原样保留）
// 再按路径段编码。java.net.URL 解析不了的地址（没有协议、协议不认识、主机或端口不合法），hutool 退回
// `new File(url).toURI()`：整串当作工作目录下的文件路径。
func removeURLQuery(raw string) (string, error) {
	if !strings.Contains(raw, "?") {
		return raw, nil
	}
	text := hutoolTrim(raw)
	if strings.HasPrefix(text, "classpath:") {
		return "", errFileURLParse // hutool 按类路径资源查找，查不到时 Java 抛空指针
	}
	if prefix, path, ok := web.SplitURL(text); ok {
		return prefix + rebuildPath(path), nil
	}
	// Hutool's UrlBuilder rejects malformed bracketed HTTP(S) authorities. Keep
	// that system error instead of silently registering a local file URL.
	if looksLikeMalformedHTTPBracket(text) {
		return "", errFileURLParse
	}
	return localFileURL(text)
}

func looksLikeMalformedHTTPBracket(text string) bool {
	lower := strings.ToLower(text)
	return (strings.HasPrefix(lower, "http://[") || strings.HasPrefix(lower, "https://[")) &&
		!strings.Contains(text[8:], "]")
}

// rebuildPath hutool UrlPath：去掉首尾各一个 `/` 与空白后按 `/` 切段（保留空段），每段解码后按路径段编码，结尾的 `/` 保留。
func rebuildPath(path string) string {
	trimmed := hutoolTrim(strings.TrimSuffix(strings.TrimPrefix(hutoolTrim(path), "/"), "/"))
	var builder strings.Builder
	if trimmed != "" {
		for _, segment := range strings.Split(trimmed, "/") {
			builder.WriteByte('/')
			builder.WriteString(encodeURLPathSegment(decodeSegment(segment)))
		}
	}
	if strings.HasSuffix(path, "/") && !strings.HasSuffix(builder.String(), "/") {
		builder.WriteByte('/')
	}
	return builder.String()
}

// decodeSegment hutool URLDecoder#decodeForPath：不完整或不是十六进制的 `%` 原样保留。
func decodeSegment(segment string) string {
	decoded := make([]byte, 0, len(segment))
	for i := 0; i < len(segment); i++ {
		if segment[i] == '%' && i+2 < len(segment) {
			high, okHigh := hexValue(segment[i+1])
			low, okLow := hexValue(segment[i+2])
			if okHigh && okLow {
				decoded = append(decoded, high<<4|low)
				i += 2
				continue
			}
		}
		decoded = append(decoded, segment[i])
	}
	return web.JavaUTF8(decoded)
}

// localFileURL `new File(text).toURI()`：相对路径拼在进程的工作目录之后，合并重复的 `/`，不处理 `.` 与 `..`。
func localFileURL(text string) (string, error) {
	if !strings.HasPrefix(text, "/") {
		dir, err := os.Getwd()
		if err != nil {
			return "", err
		}
		text = filepath.ToSlash(dir) + "/" + text
	}
	var builder strings.Builder
	builder.WriteString("file:")
	for _, segment := range strings.Split(text, "/") {
		if segment != "" {
			builder.WriteByte('/')
			builder.WriteString(encodeURLPathSegment(segment))
		}
	}
	return builder.String(), nil
}
