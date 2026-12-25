package web

import (
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
)

// Params 对应 Servlet `request.getParameterValues`：查询串在前，再接请求体里的参数（bodyParameters）。
// JSON 体不算参数。
type Params struct {
	query url.Values
	form  url.Values
}

// ParamsOf 读取请求的参数。
func ParamsOf(c *gin.Context) Params {
	return Params{query: c.Request.URL.Query(), form: bodyParameters(c)}
}

// bodyParameters 按 Tomcat Request#parseParameters 取请求体里的参数：
//   - `multipart/form-data`（任何方法，Tomcat 在判断 parseBodyMethods 之前处理）：没有 filename 的部分，见 multipartFormOf；
//     解析失败或超出上限时没有请求体参数；
//   - 否则只在 POST 时读取 `application/x-www-form-urlencoded` 表单体（parseBodyMethods 默认只有 POST），
//     格式不正确的项跳过（Tomcat 跳过解析失败的参数）。表单体上限按 Connector 默认 maxPostSize 2 MiB（Go ParseForm
//     自带的是 10 MiB）：声明的长度超限时不读正文，分块正文读到超限即放弃，两种情况都没有请求体参数，查询串照常。
func bodyParameters(c *gin.Context) url.Values {
	if form := multipartFormOf(c); form != nil {
		return form.values
	}
	r := c.Request
	switch r.Method {
	case http.MethodPost:
	case http.MethodPut, http.MethodPatch, http.MethodDelete:
		return formContentParameters(c)
	default:
		return nil
	}
	if r.PostForm == nil {
		if mediaType, _, err := mime.ParseMediaType(r.Header.Get("Content-Type")); err == nil &&
			mediaType == "application/x-www-form-urlencoded" {
			if r.ContentLength > formMaxPostSize {
				r.PostForm = url.Values{}
				return r.PostForm
			}
			// 只给表单体加上限：同一请求的 JSON 体（取 token 参数时也会走到这里）不受影响
			r.Body = http.MaxBytesReader(nil, r.Body, formMaxPostSize)
			// 另记一份读到的表单体，取参数名的出现顺序（ParseForm 的 url.Values 不保留顺序）
			var raw strings.Builder
			r.Body = readCloser{io.TeeReader(r.Body, &raw), r.Body}
			_ = r.ParseForm()
			if len(r.PostForm) > 0 {
				c.Set(formNamesKey, orderedNames(raw.String()))
			}
			return r.PostForm
		}
	}
	_ = r.ParseForm()
	return r.PostForm
}

// formContentMaxSize PUT、PATCH、DELETE 表单体的读取上限。Spring 的 FormHttpMessageConverter 不设上限，这里留一个
// 足够大的值防止无界读取；超过时不当作参数（查询串照常）。
const formContentMaxSize = 10 << 20

// formContentParameters Spring Boot 默认注册的 FormContentFilter（spring.mvc.formcontent.filter.enabled）：PUT、PATCH、DELETE
// 的 `application/x-www-form-urlencoded` 请求体按 FormHttpMessageConverter 解析成参数，接在查询串之后
// （FormContentRequestWrapper）。正文随之读完，与 Java 相同；结果记在 r.PostForm，同一请求不重复读取。
func formContentParameters(c *gin.Context) url.Values {
	r := c.Request
	if r.PostForm != nil {
		return r.PostForm
	}
	r.PostForm = url.Values{}
	mediaType, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || mediaType != "application/x-www-form-urlencoded" || r.Body == nil || r.ContentLength > formContentMaxSize {
		return r.PostForm
	}
	data, err := io.ReadAll(io.LimitReader(r.Body, formContentMaxSize+1))
	if err != nil || len(data) > formContentMaxSize {
		return r.PostForm
	}
	values, _ := url.ParseQuery(string(data))
	if len(values) > 0 {
		r.PostForm = values
		c.Set(formNamesKey, orderedNames(string(data)))
	}
	return r.PostForm
}

const formNamesKey = "yudao.formNames"

type readCloser struct {
	io.Reader
	io.Closer
}

// orderedNames 按 url.ParseQuery 的拆分规则取参数名，保留首次出现的顺序（跳过 ParseQuery 也会跳过的项）。
func orderedNames(raw string) []string {
	var names []string
	seen := map[string]bool{}
	for _, pair := range strings.Split(raw, "&") {
		if pair == "" || strings.Contains(pair, ";") {
			continue
		}
		key, _, _ := strings.Cut(pair, "=")
		name, err := url.QueryUnescape(key)
		if err != nil || seen[name] {
			continue
		}
		seen[name] = true
		names = append(names, name)
	}
	return names
}

// paramNames 参数名按 Tomcat 参数表的顺序：查询串里首次出现的顺序，再接请求体参数（multipart 的表单字段或
// urlencoded 表单）；顺序无从得知的名字按字典序补在最后。
func paramNames(c *gin.Context, params Params) []string {
	var names []string
	seen := map[string]bool{}
	add := func(list []string) {
		for _, name := range list {
			if !seen[name] && (len(params.query[name]) > 0 || len(params.form[name]) > 0) {
				seen[name] = true
				names = append(names, name)
			}
		}
	}
	add(orderedNames(c.Request.URL.RawQuery))
	if form := multipartFormOf(c); form != nil {
		add(form.names)
	} else if value, ok := c.Get(formNamesKey); ok {
		list, _ := value.([]string)
		add(list)
	}
	var rest []string
	for _, values := range []url.Values{params.query, params.form} {
		for name := range values {
			if !seen[name] {
				seen[name] = true
				rest = append(rest, name)
			}
		}
	}
	sort.Strings(rest)
	return append(names, rest...)
}

// formMaxPostSize Tomcat 10.1.55 Connector 默认 maxPostSize。
const formMaxPostSize = 2 << 20

// FormPostBody Spring 6.2.19 `ServletServerHttpRequest#getBody` 对表单 POST 的处理（`@RequestBody` 读到的请求体）：
// Content-Type 含 `application/x-www-form-urlencoded`（区分大小写）的 POST 不读原始请求体，而是按参数表（查询串在前，
// 再接表单体，顺序同 paramNames）重新拼成 `名=值&…`，名与值按 `URLEncoder.encode(…, UTF-8)` 编码。不是表单 POST 时 ok 为
// false，由调用方读原始请求体。
func FormPostBody(c *gin.Context) (body string, ok bool) {
	r := c.Request
	if r.Method != http.MethodPost || !strings.Contains(r.Header.Get("Content-Type"), "application/x-www-form-urlencoded") {
		return "", false
	}
	params := ParamsOf(c)
	var b strings.Builder
	for _, name := range paramNames(c, params) {
		for _, value := range params.valuesOf(name) {
			if b.Len() > 0 {
				b.WriteByte('&')
			}
			b.WriteString(javaURLEncode(name))
			b.WriteByte('=')
			b.WriteString(javaURLEncode(value))
		}
	}
	return b.String(), true
}

// URLEncode java.net.URLEncoder#encode(s, UTF_8)，规则见 javaURLEncode（附件文件名等用）。
func URLEncode(s string) string { return javaURLEncode(s) }

// javaURLEncode java.net.URLEncoder#encode(s, UTF_8)：字母、数字与 `.-*_` 不变，空格为 `+`，其余按 UTF-8 字节写成大写
// 的 %XX。
func javaURLEncode(s string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		ch := s[i]
		switch {
		case 'a' <= ch && ch <= 'z', 'A' <= ch && ch <= 'Z', '0' <= ch && ch <= '9', ch == '.', ch == '-', ch == '*', ch == '_':
			b.WriteByte(ch)
		case ch == ' ':
			b.WriteByte('+')
		default:
			b.WriteByte('%')
			b.WriteByte(hex[ch>>4])
			b.WriteByte(hex[ch&15])
		}
	}
	return b.String()
}

// ParamsFromQuery 按查询串构造参数（测试与非 HTTP 场景用）。
func ParamsFromQuery(rawQuery string) Params {
	query, _ := url.ParseQuery(rawQuery)
	return Params{query: query}
}

func (p Params) valuesOf(key string) []string {
	var values []string
	values = append(values, p.query[key]...)
	values = append(values, p.form[key]...)
	return values
}

// All 某个参数的全部原始值。`name` 完全不存在时回退读取 `name[]`（Spring 6.2
// `RequestParamMethodArgumentResolver#resolveName`），两者都有时只用 `name`。
func (p Params) All(name string) []string {
	if values := p.valuesOf(name); len(values) > 0 {
		return values
	}
	return p.valuesOf(name + "[]")
}

// String 对应 `@RequestParam(required = false) String name`：多个值按 Spring 把 `String[]` 转成 `String` 的规则用 `,`
// 连接；参数不存在时 ok 为 false。`?name=` 得到空串。
func (p Params) String(name string) (string, bool) {
	values := p.All(name)
	if len(values) == 0 {
		return "", false
	}
	return strings.Join(values, ","), true
}

// DefaultString 对应 `@RequestParam(value = "name", defaultValue = "默认值") String name`：缺参或只有一个空串时取默认值
// （AbstractNamedValueMethodArgumentResolver 对 null 与 "" 套用默认值）；只有空白的值照原样；多个值用 `,` 连接
// （String[] 不是 ""，不套用默认值）。
func (p Params) DefaultString(name, defaultValue string) string {
	values := p.All(name)
	if len(values) == 0 || len(values) == 1 && values[0] == "" {
		return defaultValue
	}
	return strings.Join(values, ",")
}

// RequiredString 对应 `@RequestParam("name") String name`：参数缺失时报「请求参数缺失:name」。
func (p Params) RequiredString(name string) (string, error) {
	value, ok := p.String(name)
	if !ok {
		return "", exception.MissingParam(name)
	}
	return value, nil
}

// RequiredLong 对应 `@RequestParam("name") Long name`：Spring `NumberUtils.parseNumber` 去掉全部空白，
// `0x`/`0X`/`#`（可带 `-`）按十六进制；去空白后为空视同缺失；多个值只取第一个。
func (p Params) RequiredLong(name string) (int64, error) {
	value, err := p.OptionalLong(name)
	if err != nil {
		return 0, err
	}
	if value == nil {
		return 0, exception.MissingParam(name)
	}
	return *value, nil
}

// OptionalLong 对应 `@RequestParam(required = false) Long name`。多个值时取第一个；第一个转换失败时 Spring 回退为把
// `String[]` 用 `,` 连接后整体转换，报错文案按连接后的值。
func (p Params) OptionalLong(name string) (*int64, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	value, err := parseSpringLong(values[0])
	if err == nil {
		return value, nil
	}
	if len(values) == 1 {
		return nil, paramMismatch(name, "java.lang.String", "java.lang.Long", err.Error())
	}
	return nil, paramMismatch(name, "java.lang.String[]", "java.lang.Long",
		springNumberError(trimAllWhitespace(strings.Join(values, ","))))
}

// RequiredInt 对应 `@RequestParam("name") Integer name`：规则同 RequiredLong，取值范围是 int（Integer.decode、
// Integer.valueOf）。
func (p Params) RequiredInt(name string) (int32, error) {
	values := p.All(name)
	if len(values) == 0 {
		return 0, exception.MissingParam(name)
	}
	value, err := convertInt(name, values)
	if err != nil {
		return 0, err
	}
	if value == nil {
		return 0, exception.MissingParam(name)
	}
	return *value, nil
}

// DefaultInt 对应 `@RequestParam(name = "name", defaultValue = "默认值") Integer name`（Spring 6.2.19 实跑，
// output/go/spring-default-int-repeated.1LMqTA）。转换得到 null 时 Spring 套用默认值：
//   - 缺参，或只有一个值且去掉全部空白后为空：默认值（转换服务失败后回退到 CustomNumberEditor，空白按 null）；
//   - 多个值：第一个值是字面空串时默认值（转换服务取第一个元素，空串得到 null），第一个值能转换时取它、忽略其余；
//     其余情况（包括第一个值只有空白）回退到按逗号拼接后的整串转换，报 String[] 类型错误；
//   - 单个值转换失败同 RequiredInt。
func (p Params) DefaultInt(name string, defaultValue int32) (int32, error) {
	values := p.All(name)
	switch {
	case len(values) == 0, len(values) == 1 && trimAllWhitespace(values[0]) == "", len(values) > 1 && values[0] == "":
		return defaultValue, nil
	case len(values) > 1 && trimAllWhitespace(values[0]) == "":
		return 0, paramMismatch(name, "java.lang.String[]", "java.lang.Integer",
			springNumberError(trimAllWhitespace(strings.Join(values, ","))))
	}
	value, err := convertInt(name, values)
	if err != nil {
		return 0, err
	}
	return *value, nil
}

// convertInt `Integer` 参数的转换：取第一个值，去掉全部空白后为空得到 nil；失败时单值报原值，多值报逗号拼接后的整串。
func convertInt(name string, values []string) (*int32, error) {
	trimmed := trimAllWhitespace(values[0])
	if trimmed == "" {
		return nil, nil
	}
	value, ok := parseSpringInteger(trimmed, 32)
	if !ok {
		if len(values) == 1 {
			return nil, paramMismatch(name, "java.lang.String", "java.lang.Integer", springNumberError(trimmed))
		}
		return nil, paramMismatch(name, "java.lang.String[]", "java.lang.Integer",
			springNumberError(trimAllWhitespace(strings.Join(values, ","))))
	}
	result := int32(value)
	return &result, nil
}

// paramMismatch `@RequestParam` 转换失败（MethodArgumentTypeMismatchException）：
// 「请求参数类型错误:Method parameter '名称': Failed to convert value of type '来源' to required type '目标'; 原因」。
func paramMismatch(name, sourceType, requiredType, detail string) error {
	return exception.TypeMismatch(fmt.Sprintf("Method parameter '%s': Failed to convert value of type '%s' to required type '%s'; %s",
		name, sourceType, requiredType, detail))
}

// LongList `@RequestParam List<Long>` 的转换结果。Spring 把去空白后为空的段转成 null 成员，各接口在 Java 里对 null 成员
// 的结果不同（按条件匹配不到行、校验时报不存在、写库或缓存键为 null 时系统异常），由调用方按接口处理。
type LongList struct {
	// Values 非 null 成员，保持原顺序
	Values []int64
	// NullAt 第一个 null 成员之前的非 null 成员个数；没有 null 成员时为 -1
	NullAt int
}

// HasNull 是否含有 null 成员。
func (l LongList) HasNull() bool {
	return l.NullAt >= 0
}

// Empty 空集合（单个值且为空串，如 `ids=`）：没有任何成员，也没有 null 成员。
func (l LongList) Empty() bool {
	return len(l.Values) == 0 && l.NullAt < 0
}

// BeforeNull 第一个 null 成员之前的非 null 成员（Java 按顺序逐个校验时，遇到 null 之前会校验的部分）。
func (l LongList) BeforeNull() []int64 {
	if l.NullAt < 0 {
		return l.Values
	}
	return l.Values[:l.NullAt]
}

// RequiredLongList 对应 `@RequestParam("ids") List<Long> ids`：单个值按 `,` 拆分，多个值逐个转换；各段去掉全部空白后
// 为空时是 null 成员。参数缺失时报「请求参数缺失:name」。单个值为空串（`ids=`）时是空集合：StringToCollectionConverter
// 用 StringUtils.commaDelimitedListToStringArray，整个字符串为空时得到零个成员（Spring 6.2.19 实测），而 `ids=,`、
// `ids= ` 仍各段是 null 成员。转换失败的文案按 Spring 6.2.19 实测：单个值报整个值（去掉全部空白），多个值报失败的那一个。
func (p Params) RequiredLongList(name string) (LongList, error) {
	values := p.All(name)
	if len(values) == 0 {
		return LongList{}, exception.MissingParam(name)
	}
	parts, sourceType := values, "java.lang.String[]"
	if len(values) == 1 {
		parts, sourceType = strings.Split(values[0], ","), "java.lang.String"
		if values[0] == "" {
			parts = nil
		}
	}
	result := LongList{Values: make([]int64, 0, len(parts)), NullAt: -1}
	for _, part := range parts {
		value, err := parseSpringLong(part)
		if err != nil {
			failed := part
			if len(values) == 1 {
				failed = values[0]
			}
			return LongList{}, paramMismatch(name, sourceType, "java.util.List", springNumberError(trimAllWhitespace(failed)))
		}
		if value == nil {
			if result.NullAt < 0 {
				result.NullAt = len(result.Values)
			}
			continue
		}
		result.Values = append(result.Values, *value)
	}
	return result, nil
}

// RequiredStringList 对应 `@RequestParam("name") List<String> name`：单个值按 `,` 拆分后各段按 Java String#trim 去掉首尾空白
// （StringToCollectionConverter），空串得到空集合；多个值逐个原样保留（ArrayToCollectionConverter）。参数缺失时报
// 「请求参数缺失:name」。
func (p Params) RequiredStringList(name string) ([]string, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, exception.MissingParam(name)
	}
	if len(values) > 1 {
		return values, nil
	}
	if values[0] == "" {
		return []string{}, nil
	}
	parts := strings.Split(values[0], ",")
	for i, part := range parts {
		parts[i] = javaTrim(part)
	}
	return parts, nil
}

// OptionalBool 对应 `@RequestParam(required = false) Boolean name`（Spring StringToBooleanConverter）：去空白后为空视同缺失；
// true/on/yes/1 与 false/off/no/0（不区分大小写）。
func (p Params) OptionalBool(name string) (*bool, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	value, ok, err := springBool(values[0])
	if err != nil {
		// 回退到 CustomBooleanEditor 的文案：原值不去空白，多个值用 `,` 连接
		sourceType := "java.lang.String"
		if len(values) > 1 {
			sourceType = "java.lang.String[]"
		}
		return nil, paramMismatch(name, sourceType, "java.lang.Boolean",
			fmt.Sprintf("Invalid boolean value [%s]", strings.Join(values, ",")))
	}
	if !ok {
		return nil, nil
	}
	return &value, nil
}

func springBool(raw string) (value, ok bool, err error) {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "":
		return false, false, nil
	case "true", "on", "yes", "1":
		return true, true, nil
	case "false", "off", "no", "0":
		return false, true, nil
	}
	return false, false, fmt.Errorf("invalid boolean %q", raw)
}

// trimAllWhitespace Spring StringUtils.trimAllWhitespace：去掉全部 Character.isWhitespace 的字符。
func trimAllWhitespace(raw string) string {
	return strings.Map(func(r rune) rune {
		if javaWhitespace(r) {
			return -1
		}
		return r
	}, raw)
}

// JavaWhitespace 见 javaWhitespace，供其它框架包使用。
func JavaWhitespace(r rune) bool { return javaWhitespace(r) }

// javaWhitespace Java Character.isWhitespace：Unicode 空白（不含不换行空格 U+00A0、U+2007、U+202F）与 U+001C–U+001F。
func javaWhitespace(r rune) bool {
	switch r {
	case '\u00A0', '\u2007', '\u202F':
		return false
	case '\t', '\n', '\u000B', '\f', '\r', '\u001C', '\u001D', '\u001E', '\u001F':
		return true
	}
	return unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp)
}

// parseSpringLong Spring StringToNumberConverterFactory + NumberUtils.parseNumber 转 Long：去掉全部空白后为空得到 null；
// 失败时错误文案为 Java NumberFormatException 的消息（springNumberError）。
func parseSpringLong(raw string) (*int64, error) {
	trimmed := trimAllWhitespace(raw)
	if trimmed == "" {
		return nil, nil
	}
	value, ok := parseSpringInteger(trimmed, 64)
	if !ok {
		return nil, errors.New(springNumberError(trimmed))
	}
	return &value, nil
}

// springNumberError NumberUtils.parseNumber 失败时 NumberFormatException 的消息：十六进制（`0x`/`0X`/`#`，可带 `-`）
// 走 Long.decode，数字以正负号开头为「Sign character in wrong position」，其余为「For input string: "去掉前缀的值" under
// radix 16」（负数带 `-`）；十进制走 Long.valueOf，为「For input string: "值"」。
func springNumberError(text string) string {
	negative := strings.HasPrefix(text, "-")
	body := strings.TrimPrefix(text, "-")
	for _, prefix := range []string{"0x", "0X", "#"} {
		if digits, found := strings.CutPrefix(body, prefix); found {
			if strings.HasPrefix(digits, "-") || strings.HasPrefix(digits, "+") {
				return "Sign character in wrong position"
			}
			if negative {
				digits = "-" + digits
			}
			return fmt.Sprintf("For input string: \"%s\" under radix 16", digits)
		}
	}
	return fmt.Sprintf("For input string: \"%s\"", text)
}

// parseSpringInteger NumberUtils.parseNumber 的整数部分：`0x`/`0X`/`#` 前缀（可带 `-`）按十六进制，其余按
// Long.parseLong / Integer.parseInt（可带 `+`、`-`）。
func parseSpringInteger(text string, bits int) (int64, bool) {
	negative := strings.HasPrefix(text, "-")
	body := strings.TrimPrefix(text, "-")
	for _, prefix := range []string{"0x", "0X", "#"} {
		if digits, found := strings.CutPrefix(body, prefix); found {
			if digits == "" || strings.ContainsAny(digits[:1], "+-") {
				return 0, false
			}
			if negative {
				digits = "-" + digits
			}
			value, err := strconv.ParseInt(digits, 16, bits)
			return value, err == nil
		}
	}
	return parseJavaInt(text, bits)
}

// propertyMismatch 查询对象字段类型不匹配（Spring BindException → 请求参数不正确:{默认文案}）。
func propertyMismatch(property, javaType, value string) error {
	return exception.InvalidParam(fmt.Sprintf(
		"Failed to convert property value of type 'java.lang.String' to required type '%s' for property '%s'; For input string: \"%s\"",
		javaType, property, value))
}

// PropString 查询对象的 String 字段：不存在为 nil；多个值用 `,` 连接；空串原样保留（Mapper 的 likeIfPresent、
// eqIfPresent 不看空串）。
func (p Params) PropString(name string) *string {
	value, ok := p.String(name)
	if !ok {
		return nil
	}
	return &value
}

// PropInt 查询对象的 Integer 字段：去掉全部空白后为空按 null；类型不匹配报「请求参数不正确:Failed to convert ...」。
func (p Params) PropInt(name string) (*int32, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	trimmed := trimAllWhitespace(values[0])
	if trimmed == "" {
		return nil, nil
	}
	value, ok := parseSpringInteger(trimmed, 32)
	if !ok {
		return nil, propertyMismatch(name, "java.lang.Integer", trimmed)
	}
	v := int32(value)
	return &v, nil
}

// PropLong 查询对象的 Long 字段。
func (p Params) PropLong(name string) (*int64, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	trimmed := trimAllWhitespace(values[0])
	if trimmed == "" {
		return nil, nil
	}
	value, ok := parseSpringInteger(trimmed, 64)
	if !ok {
		return nil, propertyMismatch(name, "java.lang.Long", trimmed)
	}
	return &value, nil
}

// PropBool 查询对象的 Boolean 字段。
//
// 没有该参数但有字段标记 `_name`（任意值）时，WebDataBinder#checkFieldMarkers 按空值补上，Boolean 的空值为 false；
// 字段本身出现时标记不起作用。转换失败时 ConversionService 回退 CustomBooleanEditor，错误原样回显参数值
// （Spring 6.2.19 实跑：time-range-spring-probe-r9.tsv）。
//
// WebDataBinder#doBind 先 checkFieldMarkers 再 adaptEmptyArrayIndices：标记补上的 `name` 已存在时 `name[]` 被丢弃，
// 所以 `_name=&name[]=true` 为 false（同一探针第 10 行），只有没有标记时才回退 `name[]`。
func (p Params) PropBool(name string) (*bool, error) {
	values := p.valuesOf(name)
	if len(values) == 0 {
		if len(p.valuesOf("_"+name)) > 0 {
			marked := false
			return &marked, nil
		}
		values = p.valuesOf(name + "[]")
	}
	if len(values) == 0 {
		return nil, nil
	}
	value, ok, err := springBool(values[0])
	if err != nil {
		return nil, exception.InvalidParam(fmt.Sprintf(
			"Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Boolean' for property '%s'; Invalid boolean value [%s]",
			name, values[0]))
	}
	if !ok {
		return nil, nil
	}
	return &value, nil
}

// TimeRange 查询对象的 `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`），
// 两端都可能为空。
type TimeRange [2]*time.Time

// 代码生成 pageReqVO.vm 的查询字段都带 `@Schema`（BETWEEN 另带 `@DateTimeFormat`，在其后）：转换失败的目标类型照
// Spring 带上字段注解。Java 实跑（testdata/date_query_java_probe.tsv，Go r18 改为真实生成的注解）：不带格式注解的单个
// 字段与 `name[i]` 带注解，按 `,` 拆分的单个值与多个同名值的逐元素回退不带。
const (
	schemaAnnotation         = "@io.swagger.v3.oas.annotations.media.Schema "
	dateTimeFormatAnnotation = "@org.springframework.format.annotation.DateTimeFormat "
)

// DateTimeAnnotations 查询对象日期时间字段的注解，按字段上的声明顺序：Spring 的 TypeDescriptor 照声明顺序列出注解，
// 转换失败时写进目标类型（如 `[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema
// java.time.LocalDateTime]`）。手写模块的 VO 两种顺序都有（固定 Java 实跑，testdata/hand_datetime_java_probe.tsv）。
type DateTimeAnnotations string

const (
	// SchemaThenFormat `@Schema` 在 `@DateTimeFormat` 之前（如 UserPageReqVO、FilePageReqVO 的 createTime）。
	SchemaThenFormat DateTimeAnnotations = schemaAnnotation + dateTimeFormatAnnotation
	// FormatThenSchema `@DateTimeFormat` 在 `@Schema` 之前（如 TenantPageReqVO 的 createTime、JobLogPageReqVO 的 beginTime）。
	FormatThenSchema DateTimeAnnotations = dateTimeFormatAnnotation + schemaAnnotation
)

// PropTimeRange 手写模块查询对象的 `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，另带
// `@Schema`，声明顺序为 annotations）。取值与错误同 PropDateTimeRange（Spring 对同类型字段的绑定只在注解顺序上不同）：
// 单个 `name` 按 `,` 拆分、各段 trim，失败报整个原值；多个 `name` 报逐元素回退里第一个不是 ISO 的值；`name[0]`、
// `name[1]` 逐个覆盖，失败时属性为 `name[i]`、目标类型带两个注解。r23 之前一律报 String[] 与只带 `@DateTimeFormat`
// 的单个元素，下标写法存在时忽略 `name`、各段按 strings.TrimSpace（92acd26 手写分页端点实测：五个端点的空格分隔尾点
// 业务码同为 400、文案不同）。对照固定 Java 实跑（testdata/hand_datetime_java_probe.tsv，23 个手写字段）。
func (p Params) PropTimeRange(name string, annotations DateTimeAnnotations) (TimeRange, string, error) {
	return p.dateRange(name, ParseDateTime, "java.time.LocalDateTime", isoDateTimeFallback, annotations)
}

// isoDateTimeFallback 多个同名值转换失败后 Spring 回退为不带注解的逐元素 LocalDateTime 转换：只认 ISO（带 `T`，含 `+`
// 加 5 位以上的 1–9999 年；本地化格式见 go/AGENTS.md 第 13 节）。
func isoDateTimeFallback(element string) bool {
	_, ok := ParseDateTime(element)
	return ok && isoLocalDateTime.MatchString(element)
}

// PropTime 查询对象的单个 `LocalDateTime` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，注解按声明顺序为
// annotations）：多个值取第一个（ArrayToObjectConverter），没有文本时为 nil（ParserConverter 用 StringUtils.hasText，按
// Character.isWhitespace 判断，全角空格算空白，不间断空格、U+0085、U+FEFF 不算）；有文本时不去掉首尾空白（带空白的按类型
// 错误），格式不对时回退 ISO `LocalDateTime.parse`，仍失败时报类型错误（单值的源类型为 String，多值为 String[]，目标类型
// 带字段的注解：JobLogPageReqVO 为 `@DateTimeFormat @Schema`，r23 之前缺 `@Schema`）。对照 Spring 6.2.19 DataBinder 实跑
// （testdata/datetime_format_probe.tsv 只带 `@DateTimeFormat`；hand_datetime_java_probe.tsv 为真实的 JobLogPageReqVO）。
func (p Params) PropTime(name string, annotations DateTimeAnnotations) (*time.Time, error) {
	values := p.All(name)
	if len(values) == 0 || strings.IndexFunc(values[0], func(r rune) bool { return !javaWhitespace(r) }) < 0 {
		return nil, nil
	}
	text := values[0]
	parsed, ok := ParseDateTime(text)
	if !ok {
		source := "java.lang.String"
		if len(values) > 1 {
			source = "java.lang.String[]"
		}
		return nil, localDateMismatch(source, "java.time.LocalDateTime", name, string(annotations)+"java.time.LocalDateTime", text)
	}
	return &parsed, nil
}

// PropLocalDate 查询对象的单个 `LocalDate` 字段，带 `@Schema`、不带 `@DateTimeFormat`（代码生成 pageReqVO.vm 里 DATE
// 列的非 BETWEEN 条件）。Spring 6.2.19 的 TemporalAccessorParser 先按请求语言的 SHORT 本地化格式解析，失败回退 ISO
// `LocalDate.parse`：这里只接受 ISO 的 `yyyy-MM-dd` 与 `+` 加 5 位以上的 1–9999 年（本地化格式与范围外的年份见
// go/AGENTS.md 第 13 节）。多个值取第一个，没有文本时为 nil，有文本时不去首尾空白；失败报类型错误（单值的源类型为
// String，多值为 String[]，目标类型带 `@Schema`）。结果为服务时区那一天的零点，与新增请求的 LocalDate 写库同一个取值。
// 对照固定 Java 实跑（testdata/date_query_java_probe.tsv 的 EQ 行）。
func (p Params) PropLocalDate(name string) (*time.Time, error) {
	values := p.All(name)
	if len(values) == 0 || !hasText(values[0]) {
		return nil, nil
	}
	parsed, ok := parseISOLocalDate(values[0])
	if !ok {
		source := "java.lang.String"
		if len(values) > 1 {
			source = "java.lang.String[]"
		}
		return nil, localDateMismatch(source, "java.time.LocalDate", name, schemaAnnotation+"java.time.LocalDate", values[0])
	}
	return &parsed, nil
}

// PropLocalDateRange 查询对象的 `LocalDate[]` 字段，带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`（代码生成
// pageReqVO.vm 里 DATE 列的 BETWEEN 条件）。每个元素先按严格的 `yyyy-MM-dd HH:mm:ss` 解析、只取日期，失败回退 ISO
// `LocalDate.parse`（`yyyy-MM-dd`）；带 `T` 的日期时间两者都不接受。取值规则对照 Spring 6.2.19 DataBinder 实跑：
//   - 单个 `name`（或只有 `name[]`）：空串为空数组；否则按 `,` 拆分、各段按 String#trim 去空白，空段为 null；
//     失败时报整个原值，源类型 String；
//   - 多个 `name`：逐个转换、不拆分不去空白，没有文本的为 null；有元素失败时照 Spring 回退为逐元素按不带注解的
//     LocalDate 转换，报其中第一个不是 ISO 日期的值（`yyyy-MM-dd HH:mm:ss` 在回退里也失败），源类型 String[]；
//   - `name[0]`、`name[1]`（Vue3 qs 的写法）在上面之后逐个覆盖对应元素，同一下标多个值取第一个；失败时属性为 `name[i]`，
//     目标类型带字段的两个注解（`@Schema @DateTimeFormat`，r18 之前缺 `@Schema`）。
//
// 返回的 property 是出错的属性名（供按参数名排序取第一个错误）。下标写法照 Spring 转换每一个下标（applyIndexed：
// 下标不是 int、为负，或达到 autoGrowCollectionLimit 且转换成功时为系统异常），结果只保留 0、1（mapper 的 betweenIfPresent
// 只用前两个元素）。
func (p Params) PropLocalDateRange(name string) (result TimeRange, property string, err error) {
	var conversion error
	if plain := p.All(name); len(plain) == 1 {
		if plain[0] != "" {
			for index, part := range strings.Split(plain[0], ",") {
				value, ok := rangeLocalDate(javaTrim(part))
				if !ok {
					result, conversion = TimeRange{}, localDateMismatch("java.lang.String", "java.time.LocalDate[]", name,
						"java.time.LocalDate", plain[0])
					break
				}
				if index < 2 {
					result[index] = value
				}
			}
		}
	} else if len(plain) > 1 {
		for index, part := range plain {
			value, ok := rangeLocalDate(part)
			if !ok {
				// 带注解的整体转换失败后，TypeConverterDelegate 回退为逐元素按不带注解的 LocalDate 转换（SHORT 本地化
				// 格式，再 ISO），报回退中第一个失败的元素：`yyyy-MM-dd HH:mm:ss` 在这一步也失败。Go 只认 ISO，回退
				// 不会成功（本地化格式见 go/AGENTS.md 第 13 节）
				for _, element := range plain {
					if _, ok := parseISOLocalDate(element); hasText(element) && !ok {
						part = element
						break
					}
				}
				result, conversion = TimeRange{}, localDateMismatch("java.lang.String[]", "java.time.LocalDate[]", name,
					"java.time.LocalDate", part)
				break
			}
			if index < 2 {
				result[index] = value
			}
		}
	}
	property, err = p.applyIndexed(name, &result, conversion, func(item indexedElement) (*time.Time, error) {
		value, ok := rangeLocalDate(item.values[0])
		if !ok {
			source := "java.lang.String"
			if len(item.values) > 1 {
				source = "java.lang.String[]"
			}
			return nil, localDateMismatch(source, "java.time.LocalDate", item.property,
				schemaAnnotation+dateTimeFormatAnnotation+"java.time.LocalDate", item.values[0])
		}
		return value, nil
	})
	if err != nil {
		return TimeRange{}, property, err
	}
	return result, "", nil
}

// PropDateTimeRange 代码生成 pageReqVO.vm 里 DATETIME 列 BETWEEN 条件的 `@Schema @DateTimeFormat(pattern = "yyyy-MM-dd
// HH:mm:ss") LocalDateTime[]` 字段。元素先按严格的 `yyyy-MM-dd HH:mm:ss`、失败回退 ISO `LocalDateTime.parse`（带 `T`）；
// 取值规则与 PropLocalDateRange 相同，错误照 Spring 6.2.19 实跑（testdata/date_query_java_probe.tsv 的 BETWEEN_DT 行）：
//   - 单个 `name`：按 `,` 拆分、各段 trim，失败报整个原值，源类型 String、目标类型为不带注解的 LocalDateTime；
//   - 多个 `name`：失败后回退为逐元素按不带注解的 LocalDateTime（ISO）转换，报其中第一个失败的值（`yyyy-MM-dd HH:mm:ss`
//     在回退里也失败），源类型 String[]；
//   - `name[i]`：属性为 `name[i]`，目标类型带 `@Schema @DateTimeFormat`。
//
// 手写模块的 `LocalDateTime[]` 用 PropTimeRange（同样的取值与错误，注解顺序按各 VO 的声明）。
func (p Params) PropDateTimeRange(name string) (TimeRange, string, error) {
	return p.dateRange(name, ParseDateTime, "java.time.LocalDateTime", isoDateTimeFallback, SchemaThenFormat)
}

// PropDateRange 代码生成 pageReqVO.vm 里自定义 javaType=Date 列的 BETWEEN 字段 `@Schema @DateTimeFormat(pattern =
// "yyyy-MM-dd HH:mm:ss") Date[]`：Spring 的 DateFormatter 按 SimpleDateFormat（setLenient(false)）解析（parseJavaDate），
// 没有 ISO 回退；取值、拆分与三种写法的错误同 PropDateTimeRange，目标类型为 java.util.Date。多个同名值有一个失败时，
// 不带注解的逐元素回退（ObjectToObjectConverter 的 `Date(String)`）在固定 Java 实跑里对 `yyyy-MM-dd HH:mm:ss` 与 ISO
// 都失败，报第一个有文本的值；`Date.parse` 认得的其它写法（如 `2000/01/02 12:00:00`）Java 可能回退成功，Go 不认（go/AGENTS.md
// 第 13 节）。Java 对照：output/family-six-system-infra.PUzvG2/go/r22/java-date-probe 的 BETWEEN_D 行。
func (p Params) PropDateRange(name string) (TimeRange, string, error) {
	return p.dateRange(name, parseJavaDate, "java.util.Date", func(string) bool { return false }, SchemaThenFormat)
}

// autoGrowCollectionLimit Spring DataBinder 的 autoGrowCollectionLimit 默认值：数组下标达到它时不再扩容。
const autoGrowCollectionLimit = 256

// indexedElement 查询串、表单里 `name[下标]` 形式的一个参数（`name[]` 不算，见 All）。
type indexedElement struct {
	property string // 去掉引号的规范名（PropertyTokenizer 的 canonicalName），如 createTime['1'] 为 createTime[1]
	index    int
	values   []string
}

// errInvalidArrayIndex 下标不是 int（NumberFormatException）或为负（Array.get 越界的 InvalidPropertyException）：
// 都不是 PropertyAccessException，DataBinder 不收集而直接抛出，GlobalExceptionHandler 按系统异常处理。
var errInvalidArrayIndex = errors.New("查询参数的数组下标不合法")

// indexedElements 按参数名排序（ServletRequestParameterPropertyValues 用 TreeMap）列出 `name[下标]` 的参数。下标照
// AbstractNestablePropertyAccessor#processKeyedProperty：两端同为 ' 或 " 时去掉引号，再按 Integer#parseInt 解析（parseJavaInt：
// 正负号、前导零、BMP 内的 Unicode 十进制数字都认，空白与超出 int 不认），解析失败或为负时返回错误（系统异常）。
func (p Params) indexedElements(name string) ([]indexedElement, error) {
	prefix := name + "["
	seen := map[string]bool{}
	var keys []string
	for _, source := range []url.Values{p.query, p.form} {
		for key := range source {
			if !seen[key] && strings.HasPrefix(key, prefix) && strings.HasSuffix(key, "]") && key != name+"[]" &&
				!strings.ContainsAny(key[len(prefix):len(key)-1], "[]") {
				seen[key] = true
				keys = append(keys, key)
			}
		}
	}
	sort.Strings(keys)
	elements := make([]indexedElement, 0, len(keys))
	for _, key := range keys {
		inner := key[len(prefix) : len(key)-1]
		if len(inner) >= 2 && (inner[0] == '\'' || inner[0] == '"') && inner[len(inner)-1] == inner[0] {
			inner = inner[1 : len(inner)-1]
		}
		index, ok := parseJavaInt(inner, 32)
		if !ok || index < 0 {
			return nil, fmt.Errorf("%w: %s", errInvalidArrayIndex, key)
		}
		elements = append(elements, indexedElement{
			property: prefix + inner + "]", index: int(index), values: p.valuesOf(key),
		})
	}
	return elements, nil
}

// applyIndexed `name[i]` 逐个覆盖数组元素（按参数名排序）：convert 转换第一个值，失败时按该属性登记转换错误
// （PropertyAccessException，收集后继续）；下标达到 autoGrowCollectionLimit 时先转换，转换成功后 Array.set 越界按系统异常。
// 只保留下标 0、1（mapper 的 betweenIfPresent 只用前两个元素）。conversion 为本字段已有的转换错误（plain 写法），
// 与下标写法的错误一起按属性名取最小的一个返回。
func (p Params) applyIndexed(name string, result *TimeRange, conversion error, convert func(element indexedElement) (*time.Time, error)) (string, error) {
	elements, err := p.indexedElements(name)
	if err != nil {
		return name, err
	}
	property := ""
	if conversion != nil {
		property = name
	}
	for _, element := range elements {
		value, convertErr := convert(element)
		if convertErr != nil {
			if conversion == nil || element.property < property {
				property, conversion = element.property, convertErr
			}
			continue
		}
		if element.index >= autoGrowCollectionLimit {
			return element.property, fmt.Errorf("%w: %s 超出 autoGrowCollectionLimit %d", errInvalidArrayIndex,
				element.property, autoGrowCollectionLimit)
		}
		if element.index < len(result) {
			result[element.index] = value
		}
	}
	if conversion != nil {
		return property, conversion
	}
	return "", nil
}

// dateRange PropTimeRange、PropDateTimeRange、PropDateRange 共用的取值与错误：parse 解析带 @DateTimeFormat 的单个元素，
// target 为元素的 Java 类型，fallback 判断多个同名值逐元素回退（不带注解）时该元素能否转换，annotations 为 `name[i]`
// 出错时目标类型里的字段注解（按声明顺序）。
func (p Params) dateRange(name string, parse func(string) (time.Time, bool), target string,
	fallback func(string) bool, annotations DateTimeAnnotations) (result TimeRange, property string, err error) {
	mismatch := localDateMismatch
	element := func(text string) (*time.Time, bool) {
		if !hasText(text) {
			return nil, true
		}
		parsed, ok := parse(text)
		return &parsed, ok
	}
	var conversion error
	if plain := p.All(name); len(plain) == 1 {
		if plain[0] != "" {
			for index, part := range strings.Split(plain[0], ",") {
				value, ok := element(javaTrim(part))
				if !ok {
					result, conversion = TimeRange{}, mismatch("java.lang.String", target+"[]", name, target, plain[0])
					break
				}
				if index < 2 {
					result[index] = value
				}
			}
		}
	} else if len(plain) > 1 {
		for index, part := range plain {
			value, ok := element(part)
			if !ok {
				for _, other := range plain {
					if hasText(other) && !fallback(other) {
						part = other
						break
					}
				}
				result, conversion = TimeRange{}, mismatch("java.lang.String[]", target+"[]", name, target, part)
				break
			}
			if index < 2 {
				result[index] = value
			}
		}
	}
	// 下标写法在其后逐个覆盖（参数名排序时 name 在 name[…] 之前），全部下标都转换，不只 0、1
	property, err = p.applyIndexed(name, &result, conversion, func(item indexedElement) (*time.Time, error) {
		value, ok := element(item.values[0])
		if !ok {
			source := "java.lang.String"
			if len(item.values) > 1 {
				source = "java.lang.String[]"
			}
			return nil, mismatch(source, target, item.property, string(annotations)+target, item.values[0])
		}
		return value, nil
	})
	if err != nil {
		return TimeRange{}, property, err
	}
	return result, "", nil
}

// parseJavaDate Spring DateFormatter 的 `yyyy-MM-dd HH:mm:ss`：SimpleDateFormat 加 setLenient(false)、DateFormat#parse(String)。
// 每个数字段取连续的 ASCII 数字（位数不限：`2000-1-2 1:2:3` 合法），分隔符照写；解析到秒即止、之后的文本不看
// （`12:00:00.5`、`12:00:00x` 都按 12:00:00，没有毫秒）；不认符号与 `T`。非宽松的 GregorianCalendar 要求年 ≥ 1、月日
// 存在、时 0–23、分秒 0–59（固定 Java 实跑，r22 探针 BETWEEN_D 行）；按服务时区（JVM 默认时区）取时刻，墙上时间在这个
// 时区不存在（夏令时拨快的间隙）时非宽松模式重算的字段对不上、解析失败（按 GregorianCalendar#computeTime 源码，未实跑）。
func parseJavaDate(text string) (time.Time, bool) {
	match := javaDatePrefix.FindStringSubmatch(text)
	if match == nil {
		return time.Time{}, false
	}
	fields := make([]int, 6)
	for i := range fields {
		n, err := strconv.Atoi(match[i+1])
		if err != nil {
			return time.Time{}, false
		}
		fields[i] = n
	}
	year, month, day, hour, minute, second := fields[0], fields[1], fields[2], fields[3], fields[4], fields[5]
	if year < 1 || month < 1 || month > 12 || day < 1 || hour > 23 || minute > 59 || second > 59 {
		return time.Time{}, false
	}
	// 日期按 Gregorian/Julian 混合历：1582-10-15 起为格里高利历，1582-10-04 及之前为儒略历（每 4 年一闰，`1500-02-29`
	// 合法，取对应的时刻即格里高利历 1500-03-10），中间被跳过的 1582-10-05 至 10-14 不存在（33144e8 评审 R1-GLM-03b）
	gy, gm, gd := year, time.Month(month), day
	switch julian := year < 1582 || year == 1582 && (month < 10 || month == 10 && day < 15); {
	case julian && year == 1582 && month == 10 && day > 4:
		return time.Time{}, false
	case julian:
		if day > julianDaysIn(year, time.Month(month)) {
			return time.Time{}, false
		}
		gy, gm, gd = julianToGregorian(year, time.Month(month), day)
	case day > daysIn(year, time.Month(month)):
		return time.Time{}, false
	}
	t := time.Date(gy, gm, gd, hour, minute, second, 0, TimeZone())
	if y, m, d := t.Date(); y != gy || m != gm || d != gd || t.Hour() != hour || t.Minute() != minute {
		return time.Time{}, false
	}
	return t, true
}

// julianDaysIn 儒略历某月的天数：每 4 年一闰。
func julianDaysIn(year int, month time.Month) int {
	if month == time.February && year%4 == 0 {
		return 29
	}
	return daysIn(2001, month)
}

// julianToGregorian 儒略历日期对应的（外推）格里高利历日期：经儒略日数换算。
func julianToGregorian(year int, month time.Month, day int) (int, time.Month, int) {
	a := (14 - int(month)) / 12
	y := year + 4800 - a
	m := int(month) + 12*a - 3
	jdn := day + (153*m+2)/5 + 365*y + y/4 - 32083
	const unixEpochJDN = 2440588 // 1970-01-01
	t := time.Date(1970, time.January, 1+jdn-unixEpochJDN, 0, 0, 0, 0, time.UTC)
	return t.Year(), t.Month(), t.Day()
}

// rangeLocalDate PropLocalDateRange 的单个元素：没有文本为 nil（ok 为 true）。
func rangeLocalDate(text string) (*time.Time, bool) {
	if !hasText(text) {
		return nil, true
	}
	if match := patternDateTime.FindStringSubmatch(text); match != nil {
		if _, ok := ParseDateTime(text); !ok {
			return nil, false
		}
		// 日期取文本里的年月日（LocalDateTime 不带时区、toLocalDate 即墙上日期）：不取 ParseDateTime 的结果，零点落在
		// 夏令时间隙里（America/Havana `2024-03-10 00:00:00`）time.Date 会归一化到前一晚（60afe45 复验）
		year, _ := strconv.Atoi(match[1])
		month, _ := strconv.Atoi(match[2])
		dayOfMonth, _ := strconv.Atoi(match[3])
		day := queryLocalDate(year, time.Month(month), dayOfMonth)
		return &day, true
	}
	parsed, ok := parseISOLocalDate(text)
	return &parsed, ok
}

// parseISOLocalDate ISO `LocalDate.parse`（ResolverStyle.STRICT）：`yyyy-MM-dd`，或 `+` 加 5 位以上、在 1–9999 内的年份
// （EXCEEDS_PAD：超过 4 位须带 `+`，`+02024-01-02` 即 2024-01-02，Java 实跑）；其余带符号的年份 Java 接受、超出库的
// DATE 范围，这里不接受（go/AGENTS.md 第 13 节）。结果为这一天在服务时区的开始时刻（queryLocalDate）。
func parseISOLocalDate(text string) (time.Time, bool) {
	match := isoLocalDate.FindStringSubmatch(text)
	if match == nil {
		signed := signedYearDate.FindStringSubmatch(text)
		if signed == nil || signed[1] != "+" || len(signed[2]) <= 4 {
			return time.Time{}, false
		}
		match = []string{signed[0], signed[2], signed[3], signed[4]}
	}
	year, _ := strconv.Atoi(match[1])
	month, _ := strconv.Atoi(match[2])
	day, _ := strconv.Atoi(match[3])
	if len(match[1]) > 4 && (year < 1 || year > 9999) {
		return time.Time{}, false
	}
	if month < 1 || month > 12 || day < 1 || day > daysIn(year, time.Month(month)) {
		return time.Time{}, false
	}
	return queryLocalDate(year, time.Month(month), day), true
}

// queryLocalDate 查询参数里 LocalDate 的取值：这一天在服务时区的开始时刻（startOfDay），日期总是这一天。60afe45 之前取
// time.Date 的零点：零点落在夏令时间隙的那天（America/Havana 2024-03-10）会归一化到前一晚 23:00，日期成了前一天。
// 整天被跳过的日期（Pacific/Apia 2011-12-30）在这个时区没有开始时刻，取同一日期、偏移为跳变前的固定时区零点——Java 的
// LocalDate 照常是这一天，按日期绑定的查询（db.LocalDateValue）同样查这一天。
func queryLocalDate(year int, month time.Month, day int) time.Time {
	loc := TimeZone()
	if t, ok := startOfDay(year, month, day, loc); ok {
		return t
	}
	name, offset := time.Date(year, month, day, 0, 0, 0, 0, loc).Add(-48 * time.Hour).Zone()
	return time.Date(year, month, day, 0, 0, 0, 0, time.FixedZone(name, offset))
}

// hasText Spring StringUtils.hasText：含有 Character.isWhitespace 以外的字符。
func hasText(text string) bool {
	return strings.IndexFunc(text, func(r rune) bool { return !javaWhitespace(r) }) >= 0
}

// localDateMismatch LocalDate 查询字段转换失败（BindException → 请求参数不正确:{默认文案}）。
func localDateMismatch(source, required, property, target, value string) error {
	return exception.InvalidParam(fmt.Sprintf(
		"Failed to convert property value of type '%s' to required type '%s' for property '%s'; "+
			"Failed to convert from type [java.lang.String] to type [%s] for value [%s]",
		source, required, property, target, value))
}

var (
	timeZoneMu sync.RWMutex
	timeZone   = time.Local
)

// SetTimeZone 设置解析请求里不带时区的日期时间所用的时区（与数据库连接、Java 服务端时区一致），启动时调用一次。
func SetTimeZone(loc *time.Location) {
	timeZoneMu.Lock()
	defer timeZoneMu.Unlock()
	timeZone = loc
}

// TimeZone 解析不带时区的日期时间所用的时区。
func TimeZone() *time.Location {
	timeZoneMu.RLock()
	defer timeZoneMu.RUnlock()
	return timeZone
}

// startOfDay 该日期在 loc 里的开始时刻（java.time LocalDate.atStartOfDay(zone)）：通常是零点；零点出现两次（拨回的时段
// 含零点，如 Asia/Hebron 2021-10-29 01:00 +03:00 拨回 00:00 +02:00）时取较早的那次（跳变前的偏移，Java 实跑 +03:00，
// 回执 output/family-six-system-infra.PUzvG2/dec15-go-e642-independent-date.r_csih7k；time.Date 不保证取哪一次，这里
// 取的是 +02:00，按跳变前的偏移改回）；零点落在夏令时跳变的间隙里（America/Havana 2024-03-10、Asia/Beirut 2024-03-31
// 在零点拨快到 01:00）时取跳变后的首个时刻——time.Date 对不存在的时刻可能归一化到前一晚，这里按所在时区段的结束时刻改到
// 跳变处。整天被跳过（Pacific/Apia 2011-12-30）时这个时区没有这一天，ok 为 false。年月日须已校验。
func startOfDay(year int, month time.Month, day int, loc *time.Location) (time.Time, bool) {
	t := time.Date(year, month, day, 0, 0, 0, 0, loc)
	target := time.Date(year, month, day, 0, 0, 0, 0, time.UTC)
	if y, m, d := t.Date(); time.Date(y, m, d, 0, 0, 0, 0, time.UTC).Before(target) {
		if _, end := t.ZoneBounds(); !end.IsZero() {
			t = end
		}
	}
	// 拨回：所在时区段开始之前的偏移更大时，同一墙上时间在跳变前也出现过，改取那一次
	if start, _ := t.ZoneBounds(); !start.IsZero() {
		_, current := t.Zone()
		_, previous := start.Add(-time.Nanosecond).Zone()
		if previous > current {
			earlier := t.Add(-time.Duration(previous-current) * time.Second)
			if earlier.Before(start) && earlier.Format(time.DateTime) == t.Format(time.DateTime) {
				t = earlier
			}
		}
	}
	y, m, d := t.Date()
	return t, y == year && m == month && d == day
}

var (
	// patternDateTime Spring 的 `yyyy-MM-dd HH:mm:ss`（严格解析：ASCII 数字、月日时分秒固定 2 位，不接受秒的小数）。`yyyy`
	// 为 EXCEEDS_PAD：4 位，或 `+` 加 5 位以上（`+02000-01-02 12:00:00` 即 2000 年，固定 Java 实跑，r22 探针 BETWEEN_DT 行）
	patternDateTime = regexp.MustCompile(`^(\+[0-9]{5,}|[0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})$`)
	// isoLocalDateTime ISO_LOCAL_DATE_TIME（不区分大小写，`T` 可以是 `t`）：年份同上；秒可省略，小数只用 `.`、0–9 位——
	// appendFraction(NANO_OF_SECOND, 0, 9, true) 的最小位数为 0，秒后只有小数点（`12:00:00.`）也接受、为整秒（固定 Java
	// 实跑 `2024-03-10T12:00:00.` 成功、空格分隔的同一写法 400，60afe45 复验；之前要求至少 1 位）
	isoLocalDateTime = regexp.MustCompile(`^(\+[0-9]{5,}|[0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{0,9}))?)?$`)
	// javaDatePrefix parseJavaDate：SimpleDateFormat `yyyy-MM-dd HH:mm:ss` 从开头解析到秒，之后的文本不看
	javaDatePrefix = regexp.MustCompile(`^([0-9]+)-([0-9]+)-([0-9]+) ([0-9]+):([0-9]+):([0-9]+)`)
	// isoLocalDate ISO_LOCAL_DATE（只接受 4 位年份）
	isoLocalDate = regexp.MustCompile(`^([0-9]{4})-([0-9]{2})-([0-9]{2})$`)
)

// ParseDateTime `yyyy-MM-dd HH:mm:ss`（严格），失败时回退 ISO `LocalDateTime.parse`（`yyyy-MM-ddTHH:mm[:ss[.f…]]`，
// Spring TemporalAccessorParser 没有 fallbackPatterns 时的回退），按配置的时区解释；日期与时刻按 ResolverStyle.STRICT
// 校验（2 月 30 日、24 时、60 秒都不合法）。年份为 4 位，或 `+` 加 5 位以上而在 1–9999 内（`+02000` 即 2000 年，两种
// 写法同 Java；60afe45 之前 Go 只认 4 位）；Java 还接受其余带符号的年份（`+12000`、`-0001`、`+00000`），超出 MySQL
// datetime 的范围，这里按格式错误（go/AGENTS.md 第 13 节）。
func ParseDateTime(text string) (time.Time, bool) {
	match := patternDateTime.FindStringSubmatch(text)
	if match == nil {
		match = isoLocalDateTime.FindStringSubmatch(text)
	}
	return dateTimeOf(match, TimeZone())
}

// dateTimeOf 按 patternDateTime、isoLocalDateTime 的分组校验年月日时分秒（ResolverStyle.STRICT），在 loc 上取时刻。
func dateTimeOf(match []string, loc *time.Location) (time.Time, bool) {
	if match == nil {
		return time.Time{}, false
	}
	number := func(i int) int {
		n, _ := strconv.Atoi(match[i])
		return n
	}
	year, month, day, hour, minute := number(1), number(2), number(3), number(4), number(5)
	second, nanos := 0, 0
	if match[6] != "" {
		second = number(6)
	}
	if len(match) > 7 && match[7] != "" {
		nanos = number(7)
		for range 9 - len(match[7]) {
			nanos *= 10
		}
	}
	if len(match[1]) > 4 && (year < 1 || year > 9999) {
		return time.Time{}, false
	}
	if month < 1 || month > 12 || day < 1 || day > daysIn(year, time.Month(month)) || hour > 23 || minute > 59 || second > 59 {
		return time.Time{}, false
	}
	return time.Date(year, time.Month(month), day, hour, minute, second, nanos, loc), true
}

func daysIn(year int, month time.Month) int {
	return time.Date(year, month+1, 0, 0, 0, 0, 0, time.UTC).Day()
}
