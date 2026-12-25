package web

import (
	"encoding/base64"
	"errors"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// formDataPart 按 Tomcat 10.1.55 FileUploadBase#getFieldName、#getFileName 读 multipart 部件的 Content-Disposition：
//   - 只有以 `form-data` 开头（不区分大小写，前缀匹配）且带 `name` 参数（有值）的部件是表单部件，否则 ok 为 false，
//     Tomcat 跳过这个部件（不是参数也不是文件，不计部件数）；
//   - 名称按 String#trim 去掉首尾 <= U+0020 的字符；
//   - 带 `filename` 参数（包括没有值、空值）时是文件部件，文件名同样 trim。
//
// 参数按 Tomcat ParameterParser 解析（tomcatParams），不按 RFC 严格语法，格式不规范的头也不会让整个请求失败。
func formDataPart(disposition string) (name, filename string, isFile, ok bool) {
	if !strings.HasPrefix(strings.ToLower(disposition), "form-data") {
		return "", "", false, false
	}
	params := tomcatParams(disposition)
	value := params["name"]
	if value == nil {
		return "", "", false, false
	}
	name = javaTrim(*value)
	if file, present := params["filename"]; present {
		isFile = true
		if file != nil {
			filename = javaTrim(*file)
		}
	}
	return name, filename, isFile, true
}

// tomcatParams Tomcat ParameterParser#parse(text, ';')，setLowerCaseNames(true)：
//   - 名称到 `=` 或 `;` 为止，值到不在引号内的 `;` 为止（`\` 转义引号，但转义符原样保留）；
//   - 名称、值都按 Character#isWhitespace 去掉首尾空白，值首尾都是 `"` 时去掉这对引号；空串视为没有值（nil）；
//   - 名称以 `*` 结尾时按 RFC 2231 解码值并去掉 `*`，否则按 RFC 2047 解码值（mimeDecodeText）；字符集不支持时保留原值；
//   - 名称转小写，同名参数后出现的覆盖先出现的；没有 `=` 的名称值为 nil（`containsKey` 为真）。
func tomcatParams(text string) map[string]*string {
	chars := []rune(text)
	params := map[string]*string{}
	token := func(i1, i2 int, quoted bool) *string {
		for i1 < i2 && javaWhitespace(chars[i1]) {
			i1++
		}
		for i2 > i1 && javaWhitespace(chars[i2-1]) {
			i2--
		}
		if quoted && i2-i1 >= 2 && chars[i1] == '"' && chars[i2-1] == '"' {
			i1++
			i2--
		}
		if i2 <= i1 {
			return nil
		}
		result := string(chars[i1:i2])
		return &result
	}
	for pos := 0; pos < len(chars); {
		start := pos
		for pos < len(chars) && chars[pos] != '=' && chars[pos] != ';' {
			pos++
		}
		name := token(start, pos, false)
		var value *string
		if pos < len(chars) && chars[pos] == '=' {
			pos++
			start = pos
			quoted, escaped := false, false
			for pos < len(chars) {
				ch := chars[pos]
				if !quoted && ch == ';' {
					break
				}
				if !escaped && ch == '"' {
					quoted = !quoted
				}
				escaped = !escaped && ch == '\\'
				pos++
			}
			value = token(start, pos, true)
			if value != nil {
				var decoded string
				var ok bool
				if name != nil && strings.HasSuffix(*name, "*") {
					decoded, ok = rfc2231Decode(*value)
				} else {
					decoded, ok = mimeDecodeText(*value)
				}
				if ok {
					value = &decoded
				}
			}
		}
		if pos < len(chars) && chars[pos] == ';' {
			pos++
		}
		if name != nil {
			key := strings.TrimSuffix(*name, "*")
			params[strings.ToLower(key)] = value
		}
	}
	return params
}

// rfc2231Decode RFC2231Utility#decodeText：`字符集'语言'百分号编码`；没有两个 `'` 时原样返回。
// 百分号后的非十六进制字符按 0 处理，结尾不完整的 `%` 序列丢弃，其它字符取 UTF-16 码元的低 8 位（与 Tomcat 一致）。
// 字符集不支持时 ok 为 false，调用方保留原值。
func rfc2231Decode(text string) (string, bool) {
	first := strings.IndexByte(text, '\'')
	if first < 0 {
		return text, true
	}
	second := strings.IndexByte(text[first+1:], '\'')
	if second < 0 {
		return text, true
	}
	units := utf16.Encode([]rune(text[first+1+second+1:]))
	data := make([]byte, 0, len(units))
	for i := 0; i < len(units); {
		unit := units[i]
		i++
		if unit != '%' {
			data = append(data, byte(unit))
			continue
		}
		if i > len(units)-2 {
			break
		}
		data = append(data, hexNibble(units[i])<<4|hexNibble(units[i+1]))
		i += 2
	}
	return decodeCharset(data, text[:first])
}

func hexNibble(unit uint16) byte {
	switch c := unit & 0x7f; {
	case c >= '0' && c <= '9':
		return byte(c - '0')
	case c >= 'a' && c <= 'f':
		return byte(c-'a') + 10
	case c >= 'A' && c <= 'F':
		return byte(c-'A') + 10
	}
	return 0
}

var (
	errEncodedWord      = errors.New("不是 RFC 2047 编码字")
	errUnsupportedValue = errors.New("RFC 2047 编码或字符集不支持")
)

// mimeDecodeText Tomcat MimeUtility#decodeText：含 `=?` 时按空白（空格、制表、回车、换行）切词，`=?` 开头的词按
// RFC 2047 解码；相邻两个编码字之间的空白丢弃，其它空白保留。编码字格式不对时当普通词；编码不支持或解码失败时
// ok 为 false，调用方保留整个原值（Tomcat 捕获 UnsupportedEncodingException 后保留原值）。
func mimeDecodeText(text string) (string, bool) {
	if !strings.Contains(text, "=?") {
		return text, true
	}
	isSpace := func(c byte) bool { return c == ' ' || c == '\t' || c == '\r' || c == '\n' }
	var out strings.Builder
	startSpace, endSpace := -1, -1
	previousEncoded := false
	for offset := 0; offset < len(text); {
		if isSpace(text[offset]) {
			startSpace = offset
			for offset < len(text) {
				if !isSpace(text[offset]) {
					endSpace = offset
					break
				}
				offset++
			}
			continue
		}
		wordStart := offset
		for offset < len(text) && !isSpace(text[offset]) {
			offset++
		}
		word := text[wordStart:offset]
		if strings.HasPrefix(word, "=?") {
			decoded, err := decodeEncodedWord(word)
			if errors.Is(err, errUnsupportedValue) {
				return "", false
			}
			if err == nil {
				if !previousEncoded && startSpace != -1 {
					out.WriteString(text[startSpace:endSpace])
					startSpace = -1
				}
				previousEncoded = true
				out.WriteString(decoded)
				continue
			}
		}
		if startSpace != -1 {
			out.WriteString(text[startSpace:endSpace])
			startSpace = -1
		}
		previousEncoded = false
		out.WriteString(word)
	}
	return out.String(), true
}

// decodeEncodedWord MimeUtility#decodeWord：`=?字符集?B 或 Q?编码文本?=`，`?=` 之后的字符忽略。
// Base64 非法时 Java 抛出未捕获的 IllegalArgumentException，这里按不支持处理（保留原值）。
func decodeEncodedWord(word string) (string, error) {
	charsetEnd := strings.IndexByte(word[2:], '?')
	if charsetEnd < 0 {
		return "", errEncodedWord
	}
	charsetEnd += 2
	encodingEnd := strings.IndexByte(word[charsetEnd+1:], '?')
	if encodingEnd < 0 {
		return "", errEncodedWord
	}
	encodingEnd += charsetEnd + 1
	textEnd := strings.Index(word[encodingEnd+1:], "?=")
	if textEnd < 0 {
		return "", errEncodedWord
	}
	encoded := word[encodingEnd+1 : encodingEnd+1+textEnd]
	if encoded == "" {
		return "", nil
	}
	var data []byte
	var err error
	switch word[charsetEnd+1 : encodingEnd] {
	case "B":
		if len(encoded)%4 == 0 {
			data, err = base64.StdEncoding.DecodeString(encoded)
		} else {
			data, err = base64.RawStdEncoding.DecodeString(encoded)
		}
	case "Q":
		data, err = quotedPrintableDecode(encoded)
	default:
		return "", errUnsupportedValue
	}
	if err != nil {
		return "", errUnsupportedValue
	}
	charset := strings.ToLower(word[2:charsetEnd])
	switch charset {
	case "utf-8", "utf8":
		charset = "utf-8"
	case "us-ascii", "x-us-ascii":
		// MimeUtility 的 MIME2JAVA 把 us-ascii 映射成 ISO-8859-1
		charset = "iso-8859-1"
	}
	decoded, ok := decodeCharset(data, charset)
	if !ok {
		return "", errUnsupportedValue
	}
	return decoded, nil
}

// quotedPrintableDecode Tomcat QuotedPrintableDecoder：`_` 为空格，`=XX` 为一个字节，`=\r\n` 为软换行；
// 非 ASCII 字符先按 US-ASCII 编码成 `?`。
func quotedPrintableDecode(text string) ([]byte, error) {
	data := make([]byte, 0, len(text))
	for _, r := range text {
		if r >= utf8.RuneSelf {
			r = '?'
		}
		data = append(data, byte(r))
	}
	out := make([]byte, 0, len(data))
	for i := 0; i < len(data); {
		c := data[i]
		i++
		switch c {
		case '_':
			out = append(out, ' ')
		case '=':
			if i+1 >= len(data) {
				return nil, errUnsupportedValue
			}
			b1, b2 := data[i], data[i+1]
			i += 2
			if b1 == '\r' {
				if b2 != '\n' {
					return nil, errUnsupportedValue
				}
				continue
			}
			h1, h2 := hexValue(b1), hexValue(b2)
			if h1 < 0 || h2 < 0 {
				return nil, errUnsupportedValue
			}
			out = append(out, byte(h1<<4|h2))
		default:
			out = append(out, c)
		}
	}
	return out, nil
}

func hexValue(c byte) int {
	switch {
	case c >= '0' && c <= '9':
		return int(c - '0')
	case c >= 'a' && c <= 'f':
		return int(c-'a') + 10
	case c >= 'A' && c <= 'F':
		return int(c-'A') + 10
	}
	return -1
}

// charsetFamily 字符集名（ASCII 不区分大小写）对应的 UTF-8、ISO-8859-1、US-ASCII 规范名，其它为空串。
// 只认这三个字符集，名称与别名按固定 JDK 17（17.0.17）`Charset#aliases()` 的全表
// （output/go/charset-alias/result.log）。
func charsetFamily(charset string) string {
	for i := 0; i < len(charset); i++ {
		if charset[i] >= utf8.RuneSelf {
			return ""
		}
	}
	switch strings.ToLower(charset) {
	case "utf-8", "utf8", "unicode-1-1-utf-8":
		return "UTF-8"
	case "iso-8859-1", "819", "8859_1", "ibm-819", "ibm819", "iso8859-1", "iso8859_1", "iso_8859-1",
		"iso_8859-1:1987", "iso_8859_1", "cp819", "csisolatin1", "iso-ir-100", "l1", "latin1":
		return "ISO-8859-1"
	case "us-ascii", "646", "ansi_x3.4-1968", "ansi_x3.4-1986", "ascii", "ibm367", "iso646-us",
		"iso_646.irv:1991", "ascii7", "cp367", "csascii", "default", "iso-ir-6", "iso_646.irv:1983", "us":
		return "US-ASCII"
	}
	return ""
}

// decodeCharset `new String(bytes, 字符集名)`，只支持 UTF-8、ISO-8859-1、US-ASCII 及其常见别名（不区分大小写）；
// 其它字符集 ok 为 false（Java 能解码 GBK 等，这里保留原值，见 go/AGENTS.md）。
func decodeCharset(data []byte, charset string) (string, bool) {
	switch charsetFamily(charset) {
	case "UTF-8":
		return javaUTF8(data), true
	case "ISO-8859-1":
		runes := make([]rune, len(data))
		for i, b := range data {
			runes[i] = rune(b)
		}
		return string(runes), true
	case "US-ASCII":
		runes := make([]rune, len(data))
		for i, b := range data {
			runes[i] = rune(b)
			if b >= utf8.RuneSelf {
				runes[i] = utf8.RuneError
			}
		}
		return string(runes), true
	}
	return "", false
}

// JavaUTF8 `new String(bytes, UTF_8)`，见 javaUTF8。
func JavaUTF8(data []byte) string {
	return javaUTF8(data)
}

// javaUTF8 按 Java UTF-8 解码器的替换方式解码：每个非法序列（javaMalformedLength）替换为一个 U+FFFD，例如截断的 E4 B8、
// 代理码 ED A0 80 都得到一个 U+FFFD（Go 的 DecodeRune 逐字节替换）。new String 与 InputStreamReader 结果相同（JDK 17 实跑）。
func javaUTF8(data []byte) string {
	var out strings.Builder
	for len(data) > 0 {
		r, size := utf8.DecodeRune(data)
		if r != utf8.RuneError || size > 1 {
			out.WriteRune(r)
			data = data[size:]
			continue
		}
		out.WriteRune(utf8.RuneError)
		data = data[javaMalformedLength(data):]
	}
	return out.String()
}

// javaMalformedLength 开头的非法 UTF-8 序列按 JDK 计的字节数：可以作为合法序列前缀的部分，至少为 1；代理码（ED A0..BF）
// 按完整的三字节序列计。
func javaMalformedLength(data []byte) int {
	lead := data[0]
	var need int
	low, high := byte(0x80), byte(0xBF)
	switch {
	case lead >= 0xC2 && lead <= 0xDF:
		need = 1
	case lead == 0xE0:
		need, low = 2, 0xA0
	case lead >= 0xE1 && lead <= 0xEF:
		need = 2
	case lead == 0xF0:
		need, low = 3, 0x90
	case lead == 0xF4:
		need, high = 3, 0x8F
	case lead >= 0xF1 && lead <= 0xF3:
		need = 3
	default:
		return 1
	}
	size := 1
	for i := 1; i <= need && i < len(data); i++ {
		if data[i] < low || data[i] > high {
			break
		}
		size++
		low, high = 0x80, 0xBF
	}
	return size
}
