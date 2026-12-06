package apilog

import (
	"sort"
	"strings"
	"unicode/utf16"

	"yudao-server-family/go/internal/framework/javajson"
)

// DefaultSanitizeKeys ApiAccessLogFilter#SANITIZE_KEYS：访问日志与错误日志的请求参数里一律删除的键（区分大小写）。
var DefaultSanitizeKeys = []string{"password", "token", "accessToken", "refreshToken", "refresh_token",
	"oldPassword", "newPassword", "secret", "clientSecret", "client_secret",
	"apiKey", "apiSecret", "accessKey", "accessSecret", "privateKey", "privateKeyPassphrase"}

func isSanitizeKey(key string, extra []string) bool {
	for _, candidate := range extra {
		if candidate == key {
			return true
		}
	}
	for _, candidate := range DefaultSanitizeKeys {
		if candidate == key {
			return true
		}
	}
	return false
}

// Param Servlet 参数表里的一项：名字与按出现顺序排列的值（查询串在前，再接请求体参数）。
type Param struct {
	Name   string
	Values []string
}

// ParamMap 对应 hutool JakartaServletUtil#getParamMap 得到的 HashMap<String, String>：多值用逗号连接，
// 遍历顺序按 Java HashMap（String#hashCode 扰动后的桶序，同桶按插入顺序）。params 须按名字在 Tomcat 参数表里
// 首次出现的顺序排列。
type ParamMap struct {
	names  []string
	values map[string]string
}

// NewParamMap 按 Tomcat 参数表的顺序逐个放进 HashMap。
func NewParamMap(params []Param) ParamMap {
	m := ParamMap{values: make(map[string]string, len(params))}
	for _, param := range params {
		if _, ok := m.values[param.Name]; !ok {
			m.names = append(m.names, param.Name)
		}
		m.values[param.Name] = strings.Join(param.Values, ",")
	}
	m.names = javaHashMapOrder(m.names)
	return m
}

// Empty 参数表为空（删除敏感键之前判断，与 CollUtil.isEmpty 一致）。
func (m ParamMap) Empty() bool {
	return len(m.names) == 0
}

// sanitized MapUtil.removeAny：删除注解与默认的敏感键，顺序不变。
func (m ParamMap) sanitized(extra []string) []string {
	kept := make([]string, 0, len(m.names))
	for _, name := range m.names {
		if !isSanitizeKey(name, extra) {
			kept = append(kept, name)
		}
	}
	return kept
}

// JSON Jackson 输出的 JSON 对象（删除敏感键后）。
func (m ParamMap) JSON(extra []string) string {
	var builder strings.Builder
	builder.WriteByte('{')
	for i, name := range m.sanitized(extra) {
		if i > 0 {
			builder.WriteByte(',')
		}
		javajson.WriteString(&builder, name)
		builder.WriteByte(':')
		javajson.WriteString(&builder, m.values[name])
	}
	builder.WriteByte('}')
	return builder.String()
}

// javaHashMapOrder Java HashMap 的遍历顺序：容量从 16 起按负载因子 0.75 翻倍，桶号是 hashCode 扰动
// （h ^ h>>>16）后取低位，同桶内按插入顺序（扩容拆分保持相对顺序；同桶超过 8 个转红黑树的情况不模拟）。
func javaHashMapOrder(names []string) []string {
	capacity := 16
	for len(names) > capacity*3/4 {
		capacity *= 2
	}
	mask := uint32(capacity - 1)
	ordered := append([]string(nil), names...)
	bucket := func(name string) uint32 {
		h := javaStringHash(name)
		return (h ^ (h >> 16)) & mask
	}
	sort.SliceStable(ordered, func(i, j int) bool { return bucket(ordered[i]) < bucket(ordered[j]) })
	return ordered
}

// javaStringHash Java String#hashCode：按 UTF-16 码元 h = 31*h + c。
func javaStringHash(text string) uint32 {
	var h uint32
	for _, unit := range utf16.Encode([]rune(text)) {
		h = 31*h + uint32(unit)
	}
	return h
}

// AccessRequestParams 访问日志的 request_params（ApiAccessLogFilter#buildApiAccessLog）：
// `{"query":<参数表 JSON 的字符串或 null>,"body":<脱敏后 JSON 的字符串或 null>}`。
// body 是 JSON 请求的请求体（非 JSON 请求为 nil）。
func AccessRequestParams(params ParamMap, body []byte, extra []string) string {
	query := "null"
	if !params.Empty() {
		query = javajson.Quote(params.JSON(extra))
	}
	return `{"query":` + query + `,"body":` + bodyJSON(body, extra) + `}`
}

// ErrorRequestParams 错误日志的 request_params（GlobalExceptionHandler#buildExceptionLog）：
// query 是 JSON 对象（没有参数时为 {}），body 同访问日志。
func ErrorRequestParams(params ParamMap, body []byte, extra []string) string {
	return `{"query":` + params.JSON(extra) + `,"body":` + bodyJSON(body, extra) + `}`
}

func bodyJSON(body []byte, extra []string) string {
	if sanitized := SanitizeJSON(body, extra); sanitized != nil {
		return javajson.Quote(*sanitized)
	}
	return "null"
}

// MaxLength yudao StrUtils#maxLength(str, max)（hutool StrUtil.maxLength(str, max-3)）：按 UTF-16 码元计数，
// 超过 max-3 时取前 max-3 个码元再接 `...`。截断处落单的代理项按 MySQL Connector/J 写入时的结果记为 ?。
func MaxLength(text string, max int) string {
	limit := max - 3
	units := utf16.Encode([]rune(text))
	if len(units) <= limit {
		return text
	}
	return javaUTF16ToString(units[:limit]) + "..."
}
