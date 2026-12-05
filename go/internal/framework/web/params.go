package web

import (
	"fmt"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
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
//     格式不正确的项跳过（Tomcat 跳过解析失败的参数）。
func bodyParameters(c *gin.Context) url.Values {
	if form := multipartFormOf(c); form != nil {
		return form.values
	}
	if c.Request.Method != http.MethodPost {
		return nil
	}
	_ = c.Request.ParseForm()
	return c.Request.PostForm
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

// OptionalLong 对应 `@RequestParam(required = false) Long name`。
func (p Params) OptionalLong(name string) (*int64, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	return parseSpringLong(values[0], "java.lang.Long")
}

// RequiredLongList 对应 `@RequestParam("ids") List<Long> ids`：单个值按 `,` 拆分并逐段去空白，多个值逐个转换，
// 空段跳过。参数缺失时报「请求参数缺失:name」。
func (p Params) RequiredLongList(name string) ([]int64, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, exception.MissingParam(name)
	}
	parts := values
	if len(values) == 1 {
		parts = strings.Split(values[0], ",")
	}
	result := make([]int64, 0, len(parts))
	for _, part := range parts {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		value, err := parseSpringLong(part, "java.lang.Long")
		if err != nil {
			return nil, err
		}
		if value != nil {
			result = append(result, *value)
		}
	}
	return result, nil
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
		return nil, exception.TypeMismatch(fmt.Sprintf(
			"Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value '%s'", values[0]))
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

// parseSpringLong Spring StringToNumberConverterFactory + NumberUtils.parseNumber 转 Long。
func parseSpringLong(raw, javaType string) (*int64, error) {
	trimmed := trimAllWhitespace(raw)
	if trimmed == "" {
		return nil, nil
	}
	value, ok := parseSpringInteger(trimmed, 64)
	if !ok {
		return nil, exception.TypeMismatch(fmt.Sprintf(
			"Failed to convert value of type 'java.lang.String' to required type '%s'; For input string: \"%s\"", javaType, trimmed))
	}
	return &value, nil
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
func (p Params) PropBool(name string) (*bool, error) {
	values := p.All(name)
	if len(values) == 0 {
		return nil, nil
	}
	value, ok, err := springBool(values[0])
	if err != nil {
		return nil, propertyMismatch(name, "java.lang.Boolean", strings.TrimSpace(values[0]))
	}
	if !ok {
		return nil, nil
	}
	return &value, nil
}

// TimeRange 查询对象的 `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`），
// 两端都可能为空。
type TimeRange [2]*time.Time

// PropTimeRange 支持 Vue3 qs 的 `name[0]`/`name[1]`、重复的 `name`，以及单个值里用 `,` 分隔；按配置的时区解析，
// 格式不对时回退 ISO `LocalDateTime.parse`。
func (p Params) PropTimeRange(name string) (TimeRange, error) {
	var values [2]*string
	indexed := false
	for index := 0; index < 2; index++ {
		if found := p.valuesOf(fmt.Sprintf("%s[%d]", name, index)); len(found) > 0 {
			values[index] = &found[0]
			indexed = true
		}
	}
	if !indexed {
		all := p.All(name)
		if len(all) == 1 {
			all = strings.Split(all[0], ",")
		}
		for index := 0; index < len(all) && index < 2; index++ {
			values[index] = &all[index]
		}
	}
	var result TimeRange
	for index, value := range values {
		if value == nil || strings.TrimSpace(*value) == "" {
			continue
		}
		text := strings.TrimSpace(*value)
		parsed, ok := ParseDateTime(text)
		if !ok {
			return result, exception.InvalidParam(fmt.Sprintf(
				"Failed to convert property value of type 'java.lang.String[]' to required type 'java.time.LocalDateTime[]' for property '%s'; "+
					"Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] for value [%s]",
				name, text))
		}
		result[index] = &parsed
	}
	return result, nil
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

// ParseDateTime `yyyy-MM-dd HH:mm:ss`（严格），失败时回退 ISO `LocalDateTime.parse`（`yyyy-MM-ddTHH:mm[:ss[.fff]]`）。
func ParseDateTime(text string) (time.Time, bool) {
	loc := TimeZone()
	for _, layout := range []string{"2006-01-02 15:04:05", "2006-01-02T15:04:05.999999999", "2006-01-02T15:04"} {
		if parsed, err := time.ParseInLocation(layout, text, loc); err == nil {
			return parsed, true
		}
	}
	return time.Time{}, false
}
