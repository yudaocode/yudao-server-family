package web

import (
	"regexp"
	"strconv"
	"strings"
)

// Spring ContentDisposition 识别 RFC 2047 编码字（Java 的 `[0-9a-zA-Z-_]` 写成 RE2 能接受的 `[0-9a-zA-Z_-]`）。
var (
	springBase64Word = regexp.MustCompile(`=\?([0-9a-zA-Z_-]+)\?B\?([+/0-9a-zA-Z]+=*)\?=`)
	springQPWord     = regexp.MustCompile(`=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=`)
)

// springDispositionValid 部件的 Content-Disposition 能否被 Spring 6.2.19 ContentDisposition#parse 解析
// （StandardMultipartHttpServletRequest#parseRequest 对 Tomcat 接受的每个表单部件调用，失败时整个请求按
// MultipartException 报系统异常）。只判断会抛异常的情形，不取值：
//   - 按不在引号内的 `;` 切分（`\` 转义引号），各段 String#trim 后跳过空段；类型之后的每一段必须含 `=`；
//   - 值以 `"` 开头时必须还有结尾的 `"`（`x="` 截取越界）；
//   - `size` 必须是 Long#parseLong 能解析的整数；
//   - `filename*` 带 `字符集'语言'` 时字符集只能是 UTF-8 或 ISO-8859-1（Assert），否则按 US-ASCII；值里只能有
//     RFC 5987 attr-char 和 `%` 加两个 Integer#parseInt(16) 能解析的字符；
//   - 先于 `filename*` 出现的 `filename` 以 `=?` 开头时按编码字解码：Base64 按 java.util.Base64 基本解码器的填充规则，
//     quoted-printable 的 `=` 之后必须是两个十六进制字符；字符集名首字符须是字母或数字。
//
// 编码字的字符集只在名称不合法时报错；JDK 不支持的字符集名 Java 同样报错，这里无法逐个判定，按支持处理
// （go/AGENTS.md 第 13 节）。
func springDispositionValid(header string) bool {
	parts := springTokenize(header)
	filenameSet := false
	for _, part := range parts[1:] {
		eq := strings.IndexByte(part, '=')
		if eq < 0 {
			return false
		}
		attribute := strings.ToLower(part[:eq])
		value := part[eq+1:]
		if strings.HasPrefix(value, `"`) && strings.HasSuffix(part, `"`) {
			if eq+2 > len(part)-1 {
				return false
			}
			value = part[eq+2 : len(part)-1]
		}
		switch {
		case attribute == "filename*":
			if !rfc5987Valid(value) {
				return false
			}
			filenameSet = true
		case attribute == "filename" && !filenameSet:
			if strings.HasPrefix(value, "=?") && !encodedWordsValid(value) {
				return false
			}
			filenameSet = true
		case attribute == "size":
			if _, err := strconv.ParseInt(value, 10, 64); err != nil {
				return false
			}
		}
	}
	return true
}

// springTokenize ContentDisposition#tokenize：第一段是类型，其余按不在引号内的 `;` 切分并 trim，空段跳过。
func springTokenize(header string) []string {
	index := strings.IndexByte(header, ';')
	if index < 0 {
		return []string{javaTrim(header)}
	}
	parts := []string{javaTrim(header[:index])}
	for index < len(header) {
		next := index + 1
		quoted, escaped := false, false
		for next < len(header) {
			ch := header[next]
			if ch == ';' && !quoted {
				break
			}
			if !escaped && ch == '"' {
				quoted = !quoted
			}
			escaped = !escaped && ch == '\\'
			next++
		}
		if part := javaTrim(header[index+1 : next]); part != "" {
			parts = append(parts, part)
		}
		index = next
	}
	return parts
}

// rfc5987Valid `filename*` 的值能否解码（ContentDisposition#parse 的 filename* 分支与 decodeRfc5987Filename）。
func rfc5987Valid(value string) bool {
	encoded := value
	if first := strings.IndexByte(value, '\''); first >= 0 {
		if second := strings.IndexByte(value[first+1:], '\''); second >= 0 {
			family := charsetFamily(javaTrim(value[:first]))
			if family != "UTF-8" && family != "ISO-8859-1" {
				return false
			}
			encoded = value[first+1+second+1:]
		}
	}
	for i := 0; i < len(encoded); {
		b := encoded[i]
		switch {
		case rfc5987AttrChar(b):
			i++
		case b == '%' && i < len(encoded)-2:
			if _, err := strconv.ParseInt(encoded[i+1:i+3], 16, 32); err != nil {
				return false
			}
			i += 3
		default:
			// 非 ASCII 字符按字符集取字节后都不是 attr-char，同样报错
			return false
		}
	}
	return true
}

func rfc5987AttrChar(c byte) bool {
	return c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || strings.IndexByte("!#$&+-.^_`|~", c) >= 0
}

// encodedWordsValid 以 `=?` 开头的 filename：先找 Base64 编码字，没有再找 quoted-printable 编码字，都没有时原样取值。
func encodedWordsValid(value string) bool {
	if words := springBase64Word.FindAllStringSubmatch(value, -1); len(words) > 0 {
		for _, word := range words {
			if !javaCharsetName(word[1]) || !javaBase64Valid(word[2]) {
				return false
			}
		}
		return true
	}
	for _, word := range springQPWord.FindAllStringSubmatch(value, -1) {
		if !javaCharsetName(word[1]) {
			return false
		}
		text := word[2]
		for i := 0; i < len(text); i++ {
			if text[i] == '=' && i < len(text)-2 {
				if hexValue(text[i+1]) < 0 || hexValue(text[i+2]) < 0 {
					return false
				}
				i += 2
			}
		}
	}
	return true
}

// javaCharsetName Charset#checkName：首字符必须是字母或数字（编码字的正则已限定其余字符）。
func javaCharsetName(name string) bool {
	c := name[0]
	return c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z'
}

// javaBase64Valid java.util.Base64 基本解码器能否解码（字符已由正则限定为 Base64 字母表加结尾的 `=`）：没有填充时
// 最后一组不能只有 1 个字符；有填充时只能是 2 个字符加 `==` 或 3 个字符加 `=`，之后不能再有字符。
func javaBase64Valid(text string) bool {
	data := strings.TrimRight(text, "=")
	pads := len(text) - len(data)
	switch len(data) % 4 {
	case 0:
		return pads == 0
	case 1:
		return false
	case 2:
		return pads == 0 || pads == 2
	default:
		return pads == 0 || pads == 1
	}
}
