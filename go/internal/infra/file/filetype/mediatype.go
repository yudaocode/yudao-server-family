package filetype

import (
	"regexp"
	"sort"
	"strings"
)

// mediaType 对应 Tika 的 org.apache.tika.mime.MediaType：小写的 type/subtype 加按键排序的参数，
// 相等与排序都按规范化后的字符串。
type mediaType struct {
	str       string
	slash     int
	semicolon int
	params    map[string]string
}

// javaWhitespace 是 Java 正则 \s 的字符集合（比 Go 的 \s 多一个 \x0B）。
const javaWhitespace = ` \t\n\x0B\f\r`

// mediaTypeValidChars 对应 MediaType.VALID_CHARS。Java 源码里的 `\c\(` 是控制字符转义（0x1C），
// 其余字符与 RFC 2045 的 token 排除集一致。
const mediaTypeValidChars = `([^\x1c()<>@,;:\\"/\[\]?=` + javaWhitespace + `]+)`

var (
	mediaTypePattern = regexp.MustCompile(`(?s)\A[` + javaWhitespace + `]*` + mediaTypeValidChars +
		`[` + javaWhitespace + `]*/[` + javaWhitespace + `]*` + mediaTypeValidChars +
		`[` + javaWhitespace + `]*(\z|;.*)\z`)
	// 对应 CHARSET_FIRST_PATTERN（TIKA-350：charset 参数写在最前）。注意 Java 源码里的 `[^\c;\s]`
	// 中 `\c;` 是控制字符 `{`，并不排除分号，这里按实际语义还原。
	mediaTypeCharsetFirstPattern = regexp.MustCompile(`(?is)\A[` + javaWhitespace + `]*(charset[` + javaWhitespace +
		`]*=[` + javaWhitespace + `]*[^{` + javaWhitespace + `]+)[` + javaWhitespace + `]*;[` + javaWhitespace + `]*` +
		mediaTypeValidChars + `[` + javaWhitespace + `]*/[` + javaWhitespace + `]*` + mediaTypeValidChars +
		`[` + javaWhitespace + `]*\z`)
)

var (
	mediaTypeOctetStream    = mustSimpleMediaType("application/octet-stream")
	mediaTypeEmpty          = mustSimpleMediaType("application/x-empty")
	mediaTypeTextPlain      = mustSimpleMediaType("text/plain")
	mediaTypeTextHTML       = mustSimpleMediaType("text/html")
	mediaTypeApplicationXML = mustSimpleMediaType("application/xml")
	mediaTypeApplicationZip = mustSimpleMediaType("application/zip")
)

func mustSimpleMediaType(s string) *mediaType {
	t := parseMediaType(s)
	if t == nil {
		panic("filetype: invalid media type " + s)
	}
	return t
}

// newMediaType 对应 MediaType(String, String, Map)：类型名、子类型名去空白并转小写，参数按键排序。
func newMediaType(typ, subtype string, params map[string]string) *mediaType {
	typ = strings.ToLower(strings.TrimFunc(typ, func(r rune) bool { return r <= ' ' }))
	subtype = strings.ToLower(strings.TrimFunc(subtype, func(r rune) bool { return r <= ' ' }))
	t := &mediaType{slash: len(typ), semicolon: len(typ) + 1 + len(subtype)}
	if len(params) == 0 {
		t.str = typ + "/" + subtype
		return t
	}
	sorted := make(map[string]string, len(params))
	for k, v := range params {
		sorted[strings.ToLower(strings.TrimFunc(k, func(r rune) bool { return r <= ' ' }))] = v
	}
	keys := make([]string, 0, len(sorted))
	for k := range sorted {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var b strings.Builder
	b.WriteString(typ)
	b.WriteByte('/')
	b.WriteString(subtype)
	for _, k := range keys {
		b.WriteString("; ")
		b.WriteString(k)
		b.WriteByte('=')
		v := sorted[k]
		if strings.ContainsAny(v, "()<>@,;:\\\"/[]?= \t\n\x0B\f\r") {
			b.WriteByte('"')
			for _, c := range v {
				if strings.ContainsRune("()<>@,;:\\\"/[]?=", c) {
					b.WriteByte('\\')
				}
				b.WriteRune(c)
			}
			b.WriteByte('"')
		} else {
			b.WriteString(v)
		}
	}
	t.str = b.String()
	t.params = sorted
	return t
}

// newMediaTypeWithParams 对应 MediaType(MediaType, Map)：在已有类型上并入参数，同名参数以新值为准。
func newMediaTypeWithParams(t *mediaType, params map[string]string) *mediaType {
	return newMediaType(t.typeName(), t.subtype(), unionParams(t.params, params))
}

func unionParams(a, b map[string]string) map[string]string {
	if len(a) == 0 {
		return b
	}
	if len(b) == 0 {
		return a
	}
	u := make(map[string]string, len(a)+len(b))
	for k, v := range a {
		u[k] = v
	}
	for k, v := range b {
		u[k] = v
	}
	return u
}

func isSimpleMediaName(name string) bool {
	for i := 0; i < len(name); i++ {
		c := name[i]
		if c != '-' && c != '+' && c != '.' && c != '_' && !('0' <= c && c <= '9') && !('a' <= c && c <= 'z') {
			return false
		}
	}
	return len(name) > 0
}

// parseMediaType 对应 MediaType.parse：无法解析时返回 nil。
func parseMediaType(s string) *mediaType {
	slash := strings.IndexByte(s, '/')
	if slash == -1 {
		return nil
	}
	if isSimpleMediaName(s[:slash]) && isSimpleMediaName(s[slash+1:]) {
		return &mediaType{str: s, slash: slash, semicolon: len(s)}
	}
	if m := mediaTypePattern.FindStringSubmatch(s); m != nil {
		return newMediaType(m[1], m[2], parseMediaTypeParameters(m[3]))
	}
	if m := mediaTypeCharsetFirstPattern.FindStringSubmatch(s); m != nil {
		return newMediaType(m[2], m[3], parseMediaTypeParameters(m[1]))
	}
	return nil
}

// parseMediaTypeParameters 对应 MediaType.parseParameters：把 `; k1=v1; k2=v2` 拆成键值对，
// 与 Java 一样不完整处理带引号的分号和等号。
func parseMediaTypeParameters(s string) map[string]string {
	if s == "" {
		return nil
	}
	params := map[string]string{}
	for len(s) > 0 {
		key := s
		value := ""
		if i := strings.IndexByte(s, ';'); i != -1 {
			key = s[:i]
			s = s[i+1:]
		} else {
			s = ""
		}
		if i := strings.IndexByte(key, '='); i != -1 {
			value = key[i+1:]
			key = key[:i]
		}
		key = strings.TrimFunc(key, func(r rune) bool { return r <= ' ' })
		if len(key) > 0 {
			params[key] = unquoteMediaTypeValue(strings.TrimFunc(value, func(r rune) bool { return r <= ' ' }))
		}
	}
	return params
}

func unquoteMediaTypeValue(s string) string {
	for strings.HasPrefix(s, "\"") || strings.HasPrefix(s, "'") {
		s = s[1:]
	}
	for strings.HasSuffix(s, "\"") || strings.HasSuffix(s, "'") {
		s = s[:len(s)-1]
	}
	return s
}

func (t *mediaType) String() string { return t.str }

func (t *mediaType) typeName() string { return t.str[:t.slash] }

func (t *mediaType) subtype() string { return t.str[t.slash+1 : t.semicolon] }

func (t *mediaType) hasParameters() bool { return len(t.params) > 0 }

// baseType 对应 getBaseType：去掉参数。
func (t *mediaType) baseType() *mediaType {
	if len(t.params) == 0 {
		return t
	}
	return parseMediaType(t.str[:t.semicolon])
}

func (t *mediaType) equals(o *mediaType) bool {
	return t != nil && o != nil && t.str == o.str
}
