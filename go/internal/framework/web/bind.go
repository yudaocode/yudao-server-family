package web

import (
	"bytes"
	stdjson "encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/gin-gonic/gin"
	"github.com/go-playground/validator/v10"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/common/util/str"
)

// maxBodyBytes 请求体上限（家族自定，Java 没有对应的 JSON 体积限制，见 go/AGENTS.md「与 Java 的差异」），
// 超出时返回 400「请求体过大，请调整后重试」。
const maxBodyBytes = 32 << 20

// utf8BOM Jackson 按字节读取 UTF-8 时跳过开头的 BOM。
var utf8BOM = []byte{0xEF, 0xBB, 0xBF}

// BindJSON 对应 Java `@RequestBody @Valid`：要求 JSON 内容类型，按固定 Java DTO 的字段类型做 Jackson 默认的
// 标量转换，再按字段声明顺序校验。dst 必须是结构体指针，字段用 `json` 标签命名。
//
// 已用 Jackson 2.21.4 实跑对照（Spring Boot 关闭 FAIL_ON_UNKNOWN_PROPERTIES，错误文案按 yudao
// GlobalExceptionHandler：InvalidFormatException →「请求参数类型错误:原值」，其它 MismatchedInputException →
// 「请求参数类型错误:字段」，其余 JSON 异常 → 500 系统异常；用例见 web_test.go TestDecodeJSONMatchesJackson）：
//   - String 字段：字符串原样保留（含空串、"null"）；数字按原文、布尔转成文本；对象、数组报「请求参数类型错误:字段」。
//   - Integer/Long 字段（*int32、*int64）：JSON 整数原样，超出范围按系统异常；JSON 浮点先按未截断的值判断范围
//     （越界按系统异常），再向零截断。字符串按 Java String#trim 去掉首尾 <= U+0020 的字符后：空串与 "null" 视为
//     null；按 Integer.parseInt / Long.parseLong 解析（可带一个正负号，BMP 内的 Unicode 十进制数字都算数字）；
//     小数、指数、十六进制、其它字符或超出范围报「请求参数类型错误:去空白后的原值」。布尔、对象、数组报
//     「请求参数类型错误:字段」。
//   - Boolean 字段：布尔；JSON 整数（任意大小）非 0 为 true；JSON 浮点报「请求参数类型错误:字段」；字符串 trim 后
//     true/True/TRUE、false/False/FALSE，空串与 "null" 视为 null，其它报「请求参数类型错误:原值」。
//   - 成员按文档顺序逐个处理，第一个错误即返回，之后的输入不再解析；同名成员依次赋值，最后一个生效；未知成员忽略
//     （但仍须是合法 JSON）。
//   - 根值不是对象报「请求参数类型错误」；根对象读完后的剩余输入不再解析（FAIL_ON_TRAILING_TOKENS 默认关闭）。
//   - 开头的 UTF-8 BOM 跳过。请求体为空或为 null：「请求参数类型错误: request body 缺失」；只有空白：
//     「请求参数类型错误」；JSON 语法错误按系统异常。
func BindJSON(c *gin.Context, dst any) error {
	contentType := c.GetHeader("Content-Type")
	if !isJSON(contentType) {
		// AbstractMessageConverterMethodArgumentResolver：没有能读的转换器时，非 POST/PUT/PATCH，或没有 Content-Type
		// 且没有请求体，按「没有请求体」处理（Required request body is missing），其余才是不支持的媒体类型
		switch method := c.Request.Method; {
		case method != http.MethodPost && method != http.MethodPut && method != http.MethodPatch,
			contentType == "" && !hasBody(c.Request):
			return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
		}
		shown := contentType
		if shown == "" {
			// Spring 对缺失的 Content-Type 按 application/octet-stream 处理
			shown = "application/octet-stream"
		}
		return exception.Of(exception.BadRequest.Code, fmt.Sprintf("请求类型不正确:Content-Type '%s' is not supported", shown))
	}
	body, err := io.ReadAll(io.LimitReader(c.Request.Body, maxBodyBytes+1))
	if err != nil {
		return fmt.Errorf("读取请求体失败: %w", err)
	}
	if len(body) > maxBodyBytes {
		return exception.Of(exception.BadRequest.Code, "请求体过大，请调整后重试")
	}
	if err := DecodeJSON(body, dst); err != nil {
		return err
	}
	return Validate(dst)
}

// hasBody EmptyBodyCheckingHttpInputMessage：试读一个字节判断有没有请求体，读到的内容放回去。
func hasBody(r *http.Request) bool {
	if r.Body == nil || r.Body == http.NoBody {
		return false
	}
	var first [1]byte
	n, _ := io.ReadFull(r.Body, first[:])
	if n == 0 {
		return false
	}
	r.Body = readCloser{io.MultiReader(bytes.NewReader(first[:n]), r.Body), r.Body}
	return true
}

func isJSON(contentType string) bool {
	mediaType, _, err := mime.ParseMediaType(contentType)
	if err != nil {
		return false
	}
	return mediaType == "application/json" || (strings.HasPrefix(mediaType, "application/") && strings.HasSuffix(mediaType, "+json"))
}

// DecodeJSON 按 BindJSON 的规则把 JSON 对象解析进结构体，不做校验。
func DecodeJSON(body []byte, dst any) error {
	if len(body) == 0 {
		return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
	}
	body = bytes.TrimPrefix(body, utf8BOM)
	if len(bytes.Trim(body, " \t\r\n")) == 0 { // 只看 JSON 空白，其它字符交给解析器报语法错误
		return exception.TypeMismatch("")
	}
	return decodeObject(body, dst, "")
}

// DecodeNestedJSON 解析嵌套对象（stdjson.RawMessage 字段的原文）：规则同 DecodeJSON，类型错误的字段路径带上外层路径
// （GlobalExceptionHandler#getJsonPath，如 `table.scene`、`columns[0].nullable`）；不是对象时报「请求参数类型错误:路径」。
func DecodeNestedJSON(raw []byte, dst any, path string) error {
	return decodeObject(raw, dst, path)
}

// DecodeNestedArray 解析对象数组（stdjson.RawMessage 字段的原文）：不是数组时报「请求参数类型错误:路径」；每个成员交给
// element（下标从 0 开始，成员为 JSON null 时原文为 nil）。
func DecodeNestedArray(raw []byte, path string, element func(index int, item stdjson.RawMessage) error) error {
	var items []stdjson.RawMessage
	if len(raw) == 0 || raw[0] != '[' {
		return exception.TypeMismatch(path)
	}
	if err := stdjson.Unmarshal(raw, &items); err != nil {
		return fmt.Errorf("解析 JSON 请求体字段 %s 失败: %w", path, err)
	}
	for i, item := range items {
		if string(item) == "null" {
			item = nil
		}
		if err := element(i, item); err != nil {
			return err
		}
	}
	return nil
}

func decodeObject(body []byte, dst any, prefix string) error {
	target := reflect.ValueOf(dst)
	if target.Kind() != reflect.Pointer || target.Elem().Kind() != reflect.Struct {
		return fmt.Errorf("BindJSON 的目标必须是结构体指针，实际是 %T", dst)
	}
	// 与 Jackson 一样按成员在文档里的顺序逐个读取、逐个赋值：遇到第一个错误即停（之后的输入不再读），
	// 同名成员依次赋值、最后一个生效；根对象读完后的输入不读（FAIL_ON_TRAILING_TOKENS 默认关闭）。
	if prefix == "" {
		if err := rootScalar(body); err != nil {
			return err
		}
	}
	decoder := stdjson.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	first, err := decoder.Token()
	if err != nil {
		return fmt.Errorf("解析 JSON 请求体失败: %w", err)
	}
	switch first {
	case nil:
		if prefix == "" {
			return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
		}
		return exception.TypeMismatch(prefix)
	case stdjson.Delim('{'):
	default:
		return exception.TypeMismatch(prefix)
	}
	if prefix != "" {
		prefix += "."
	}
	fields := fieldsByName(target.Elem().Type())
	for decoder.More() {
		key, err := decoder.Token()
		if err != nil {
			return fmt.Errorf("解析 JSON 请求体失败: %w", err)
		}
		name, _ := key.(string)
		index, known := fields[name]
		valueStart := decoder.InputOffset()
		var raw stdjson.RawMessage
		if err := decoder.Decode(&raw); err != nil {
			// Jackson 逐个记号绑定：值以 [ 或 { 开始而字段不收这种容器时，在起始记号上就报类型错误，之后的语法错误读不到
			if known && containerMismatch(target.Elem().Field(index).Type(), firstValueByte(body[valueStart:])) {
				return exception.TypeMismatch(prefix + name)
			}
			return fmt.Errorf("解析 JSON 请求体失败: %w", err)
		}
		// StreamReadConstraints 默认 maxNumberLength 1000：读到更长的数字（含未知字段里的）即失败，按系统异常
		if hasLongNumber(raw) {
			// 日志只记字段路径与分类，不带原值
			return fmt.Errorf("字段 %s: %w", prefix+name, errNumberTooLong)
		}
		if !known {
			continue
		}
		field := target.Elem().Field(index)
		if field.Type() == rawMessageType {
			// 嵌套对象、对象数组：保留原文，由调用方按同样的规则逐层解析（JSON null 为 nil）
			if string(raw) == "null" {
				field.Set(reflect.Zero(field.Type()))
			} else {
				field.SetBytes(raw)
			}
			continue
		}
		path := prefix + name
		if field.Type() == javaMapType {
			if err := assignJavaMap(field, raw, path); err != nil {
				return err
			}
			continue
		}
		var value any
		member := stdjson.NewDecoder(bytes.NewReader(raw))
		member.UseNumber()
		if err := member.Decode(&value); err != nil {
			return fmt.Errorf("解析 JSON 请求体失败: %w", err)
		}
		if field.Kind() == reflect.Slice {
			hadNull, err := assignSlice(field, value, path)
			if err != nil {
				return err
			}
			if err := nullMembers(target.Elem(), target.Elem().Type().Field(index), path, hadNull); err != nil {
				return err
			}
			continue
		}
		if err := assign(field, value, path); err != nil {
			return err
		}
	}
	if _, err := decoder.Token(); err != nil {
		return fmt.Errorf("解析 JSON 请求体失败: %w", err)
	}
	return nil
}

// errNumberTooLong Jackson StreamReadConstraints 的数字长度上限（1000 个字符）。
var errNumberTooLong = errors.New("JSON 数字长度超过 1000（Jackson StreamReadConstraints）")

const maxJSONNumberLength = 1000

var jsonNumberPattern = regexp.MustCompile(`^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$`)

func isJSONSpace(b byte) bool { return b == ' ' || b == '\t' || b == '\r' || b == '\n' }

// rootScalar 根值不是对象、数组时按 Jackson（ReaderBasedJsonParser）读第一个记号的结果：
//   - null：没有请求体；true、false、数字：类型错误（之后的输入不读）；字符串：类型错误，空白串（字符都 <= U+0020，
//     StdDeserializer#_isBlank）按空串强制转换失败，消息为「请求参数类型错误:」；
//   - 根级数字后面必须是空白或结束（_verifyRootSpace），不允许前导零；true/false/null 后面紧跟 Java 标识符字符时
//     是非法记号；这些语法错误按系统异常。
//
// 根值以 { 或 [ 开始时返回 nil，交给调用方。
func rootScalar(body []byte) error {
	i := 0
	for i < len(body) && isJSONSpace(body[i]) {
		i++
	}
	if i == len(body) {
		return nil
	}
	rest := body[i:]
	switch c := rest[0]; {
	case c == '{' || c == '[':
		return nil
	case c == '"':
		decoder := stdjson.NewDecoder(bytes.NewReader(rest))
		token, err := decoder.Token()
		if err != nil {
			return fmt.Errorf("解析 JSON 请求体失败: %w", err)
		}
		text, _ := token.(string)
		if strings.IndexFunc(text, func(r rune) bool { return r > ' ' }) < 0 {
			// 根值没有字段路径：「请求参数类型错误:」后为空（Jackson 实跑 root_probe.tsv，空串与空白串相同）
			return exception.Of(exception.BadRequest.Code, "请求参数类型错误:")
		}
		return exception.TypeMismatch("")
	case c == '-' || (c >= '0' && c <= '9'):
		end := 0
		for end < len(rest) && strings.IndexByte("0123456789+-.eE", rest[end]) >= 0 {
			end++
		}
		if !jsonNumberPattern.Match(rest[:end]) || (end < len(rest) && !isJSONSpace(rest[end])) {
			return fmt.Errorf("解析 JSON 请求体失败: 根级数字 %q 不合法", rest[:end])
		}
		if end > maxJSONNumberLength {
			return errNumberTooLong
		}
		return exception.TypeMismatch("")
	}
	for _, literal := range []string{"true", "false", "null"} {
		if !bytes.HasPrefix(rest, []byte(literal)) {
			continue
		}
		if next, _ := utf8.DecodeRune(rest[len(literal):]); len(rest) > len(literal) &&
			next >= '0' && next != ']' && next != '}' && isJavaIdentifierPart(next) {
			return fmt.Errorf("解析 JSON 请求体失败: 非法记号 %s…", literal)
		}
		if literal == "null" {
			return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
		}
		return exception.TypeMismatch("")
	}
	return fmt.Errorf("解析 JSON 请求体失败: 根值以 %q 开始", rest[0])
}

// isJavaIdentifierPart Character.isJavaIdentifierPart：字母、数字、连接符、货币符号、组合标记、字母数字型的
// 数字（Nl），以及可忽略的控制字符。
func isJavaIdentifierPart(r rune) bool {
	switch {
	case unicode.IsLetter(r), unicode.IsDigit(r), unicode.In(r, unicode.Pc, unicode.Sc, unicode.Mn, unicode.Mc, unicode.Nl):
		return true
	case r <= 0x08, r >= 0x0E && r <= 0x1B, r >= 0x7F && r <= 0x9F, unicode.Is(unicode.Cf, r):
		return true
	}
	return false
}

// firstValueByte 成员名之后（跳过空白与冒号）值的第一个字节；没有时为 0。
func firstValueByte(rest []byte) byte {
	for _, b := range rest {
		if !isJSONSpace(b) && b != ':' {
			return b
		}
	}
	return 0
}

// containerMismatch 值以 start（[ 或 {）开始时，这个字段类型在起始记号上就报类型错误：标量字段不收数组与对象，
// 集合字段不收对象。嵌套对象（RawMessage）与 Map 字段不在这里判断。
func containerMismatch(fieldType reflect.Type, start byte) bool {
	if start != '[' && start != '{' {
		return false
	}
	switch {
	case fieldType == rawMessageType, fieldType == javaMapType:
		return false
	case fieldType.Kind() == reflect.Slice:
		return start == '{'
	}
	return true
}

// hasLongNumber 原文里（字符串之外）有超过 maxJSONNumberLength 个字符的数字。
func hasLongNumber(raw []byte) bool {
	inString, escaped, run := false, false, 0
	for _, b := range raw {
		switch {
		case inString:
			switch {
			case escaped:
				escaped = false
			case b == '\\':
				escaped = true
			case b == '"':
				inString = false
			}
		case b == '"':
			inString, run = true, 0
		case (b >= '0' && b <= '9') || b == '.' || b == 'e' || b == 'E' || b == '+' || (b == '-' && run > 0):
			run++
			if run > maxJSONNumberLength {
				return true
			}
		default:
			run = 0
		}
	}
	return false
}

// fieldsByName JSON 名字到结构体字段下标。
func fieldsByName(structType reflect.Type) map[string]int {
	fields := make(map[string]int, structType.NumField())
	for i := 0; i < structType.NumField(); i++ {
		if name := jsonName(structType.Field(i)); name != "" {
			fields[name] = i
		}
	}
	return fields
}

func jsonName(field reflect.StructField) string {
	if !field.IsExported() {
		return ""
	}
	tag := field.Tag.Get("json")
	if tag == "-" {
		return ""
	}
	name, _, _ := strings.Cut(tag, ",")
	if name == "" {
		return field.Name
	}
	return name
}

var (
	timeType      = reflect.TypeOf(time.Time{})
	localDateType = reflect.TypeOf(LocalDate{})
)

// assign 按目标类型转换一个 JSON 值。
func assign(field reflect.Value, value any, path string) error {
	if field.Type() == reflect.PointerTo(timeType) {
		return assignDateTime(field, value, path)
	}
	if field.Type() == reflect.PointerTo(localDateType) {
		return assignLocalDate(field, value, path)
	}
	if field.Kind() == reflect.Slice {
		_, err := assignSlice(field, value, path)
		return err
	}
	if field.Kind() == reflect.Map || field.Kind() == reflect.Interface {
		// Map<String, Object>、Object：保留 JSON 原值，数字为 stdjson.Number（保留原文）
		if value == nil {
			field.Set(reflect.Zero(field.Type()))
			return nil
		}
		if field.Kind() == reflect.Map {
			object, ok := value.(map[string]any)
			if !ok {
				return mapMismatch(value, path)
			}
			field.Set(reflect.ValueOf(object))
			return nil
		}
		field.Set(reflect.ValueOf(value))
		return nil
	}
	if field.Kind() == reflect.Pointer {
		if value == nil {
			field.Set(reflect.Zero(field.Type()))
			return nil
		}
		element := reflect.New(field.Type().Elem())
		isNull, err := assignScalar(element.Elem(), value, path)
		if err != nil {
			return err
		}
		if isNull {
			field.Set(reflect.Zero(field.Type()))
			return nil
		}
		field.Set(element)
		return nil
	}
	if value == nil {
		field.Set(reflect.Zero(field.Type()))
		return nil
	}
	isNull, err := assignScalar(field, value, path)
	if err != nil {
		return err
	}
	if isNull {
		field.Set(reflect.Zero(field.Type()))
	}
	return nil
}

// rawMessageType 嵌套对象字段（stdjson.RawMessage），保留原文交给调用方。
var rawMessageType = reflect.TypeOf(stdjson.RawMessage(nil))

// javaMapType 按 Jackson 读成 LinkedHashMap 的 `Map<String, Object>` 字段（保留键的顺序与值的 Java 类型）。
var javaMapType = reflect.TypeOf(json.Value{})

// assignJavaMap `Map<String, Object>` 字段：null 为 null，对象按 javajson 读取，其它见 mapMismatch。
func assignJavaMap(field reflect.Value, raw stdjson.RawMessage, path string) error {
	if len(raw) == 0 || raw[0] != '{' { // Decoder 给出的 RawMessage 不带前后空白
		if string(raw) == "null" {
			field.Set(reflect.Zero(field.Type()))
			return nil
		}
		var value any
		member := stdjson.NewDecoder(bytes.NewReader(raw))
		member.UseNumber()
		if err := member.Decode(&value); err != nil {
			return fmt.Errorf("解析 JSON 请求体失败: %w", err)
		}
		return mapMismatch(value, path)
	}
	value, err := json.Parse(raw, 1)
	if err != nil {
		return fmt.Errorf("解析 JSON 请求体字段 %s 失败: %w", path, err)
	}
	field.Set(reflect.ValueOf(value))
	return nil
}

// mapMismatch Map 字段收到对象以外的值（Jackson 2.21.4 MapDeserializer 实跑，见 output/go/notify-probe）：
// 空串与只含不大于 U+0020 字符的字符串按空串强制转换失败（InvalidFormatException，原值为空串），报
// 「请求参数类型错误:」；其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。
func mapMismatch(value any, path string) error {
	if text, ok := value.(string); ok && jacksonBlank(text) {
		return exception.Of(exception.BadRequest.Code, "请求参数类型错误:")
	}
	return exception.TypeMismatch(path)
}

// jacksonBlank StdDeserializer#_isBlank：每个字符都不大于 U+0020（含空串）。
func jacksonBlank(text string) bool {
	for _, r := range text {
		if r > 0x20 {
			return false
		}
	}
	return true
}

// assignScalar 返回 isNull=true 表示按 Jackson 规则得到 null（例如数值字段收到空串或 "null"）。
// 非 ServiceError 的错误按系统异常处理（Jackson 的 InputCoercionException 不属于 yudao 处理的两类异常）。
func assignScalar(field reflect.Value, value any, path string) (bool, error) {
	switch field.Kind() {
	case reflect.String:
		switch v := value.(type) {
		case string:
			field.SetString(v)
		case stdjson.Number:
			field.SetString(v.String())
		case bool:
			field.SetString(strconv.FormatBool(v))
		default:
			return false, exception.TypeMismatch(path)
		}
		return false, nil
	case reflect.Int32, reflect.Int64:
		bits := field.Type().Bits()
		switch v := value.(type) {
		case stdjson.Number:
			n, err := jsonNumberToInt(v, bits)
			if err != nil {
				// 日志只记字段路径与分类，不带原值（可能很长，也可能是敏感输入）
				return false, fmt.Errorf("字段 %s 的数值超出 %s 范围", path, javaIntName(bits))
			}
			field.SetInt(n)
		case string:
			text := javaTrim(v)
			if text == "" || text == "null" {
				return true, nil
			}
			n, ok := parseJavaInt(text, bits)
			if !ok {
				return false, exception.TypeMismatch(text)
			}
			field.SetInt(n)
		default:
			return false, exception.TypeMismatch(path)
		}
		return false, nil
	case reflect.Bool:
		switch v := value.(type) {
		case bool:
			field.SetBool(v)
		case string:
			switch text := javaTrim(v); text {
			case "", "null":
				return true, nil
			case "true", "True", "TRUE":
				field.SetBool(true)
			case "false", "False", "FALSE":
				field.SetBool(false)
			default:
				return false, exception.TypeMismatch(text)
			}
		case stdjson.Number:
			if !isJSONInteger(v) {
				return false, exception.TypeMismatch(path)
			}
			field.SetBool(strings.Trim(strings.TrimPrefix(v.String(), "-"), "0") != "")
		default:
			return false, exception.TypeMismatch(path)
		}
		return false, nil
	default:
		return false, fmt.Errorf("BindJSON 不支持字段 %s 的类型 %s", path, field.Type())
	}
}

// assignSlice Set<Long>、List<Long>、List<String> 等集合字段：只接受 JSON 数组（Jackson 默认不开
// ACCEPT_SINGLE_VALUE_AS_ARRAY，标量与空串报「请求参数类型错误:字段」）；元素按标量规则逐个转换，路径为
// 「字段[下标]」。null 元素（含按标量规则得到 null 的，如 Long 成员收到空串）不放进结果，hadNull 报告有没有，
// 由 nullMembers 按字段处理。整个字段为 null 时结果为 nil，与空数组 [] 区分。
func assignSlice(field reflect.Value, value any, path string) (hadNull bool, err error) {
	if value == nil {
		field.Set(reflect.Zero(field.Type()))
		return false, nil
	}
	items, ok := value.([]any)
	if !ok {
		// Jackson CollectionDeserializer：空串按空串强制转换失败（InvalidFormatException，回显原值即空串），
		// 其它非数组报 MismatchedInputException（回显字段路径）
		if text, isString := value.(string); isString && text == "" {
			return false, exception.Of(exception.BadRequest.Code, "请求参数类型错误:")
		}
		return false, exception.TypeMismatch(path)
	}
	result := reflect.MakeSlice(field.Type(), 0, len(items))
	elemType := field.Type().Elem()
	for index, item := range items {
		if elemType.Kind() == reflect.Pointer {
			// List<String> 需要保留 null 成员时用 []*string：null（含按标量规则得到的 null）为 nil 指针，原位保留
			element := reflect.New(elemType).Elem()
			if err := assign(element, item, fmt.Sprintf("%s[%d]", path, index)); err != nil {
				return false, err
			}
			result = reflect.Append(result, element)
			continue
		}
		if item == nil {
			hadNull = true
			continue
		}
		element := reflect.New(field.Type().Elem()).Elem()
		isNull, err := assignScalar(element, item, fmt.Sprintf("%s[%d]", path, index))
		if err != nil {
			return false, err
		}
		if isNull {
			hadNull = true
			continue
		}
		result = reflect.Append(result, element)
	}
	field.Set(result)
	return hadNull, nil
}

// nullMembers 集合字段里有 null 成员时按字段的 `nulls` 标签处理（Java 集合会留下 null，各接口结果不同）：
//   - `nulls:"drop"`：丢弃（Java 在使用前就会把它过滤掉，例如分配角色菜单的 removeIf）；
//   - `nulls:"字段名"`：丢弃并把同一结构体里这个 bool 字段置为 true，由 service 在 Java 出错的那一步报错；
//   - 没有标签：按系统异常拒绝（Java 会把 null 原样存进库，之后读写时失败；Go 不保存 null 成员，见 go/AGENTS.md）。
//
// 同名成员重复出现时以最后一个为准。
func nullMembers(target reflect.Value, field reflect.StructField, name string, hadNull bool) error {
	switch tag := field.Tag.Get("nulls"); tag {
	case "drop":
		return nil
	case "":
		if hadNull {
			return fmt.Errorf("集合字段 %s 含 null 成员（Go 不保存 null 成员）", name)
		}
		return nil
	default:
		flag := target.FieldByName(tag)
		if !flag.IsValid() || flag.Kind() != reflect.Bool {
			return fmt.Errorf("字段 %s 的 nulls 标签指向的 %s 不是 bool 字段", name, tag)
		}
		flag.SetBool(hadNull)
		return nil
	}
}

// assignDateTime LocalDateTime 字段，对应 yudao TimestampLocalDateTimeDeserializer：取 JSON 值的文本，空白为 null；
// 整数串按毫秒时间戳；含 T 按 ISO-8601；其余按常见日期格式（Hutool DateUtil.parse 的子集）。
// 无法解析时与 Java 一样按系统异常处理（反序列化器抛出的不是 InvalidFormatException）。
func assignDateTime(field reflect.Value, value any, path string) error {
	var text string
	switch v := value.(type) {
	case nil:
		field.Set(reflect.Zero(field.Type()))
		return nil
	case string:
		text = v
	case stdjson.Number:
		text = v.String()
	case bool:
		text = strconv.FormatBool(v)
	default:
		return fmt.Errorf("字段 %s 的日期时间不是标量", path)
	}
	// StrUtil.isBlank（含 U+FEFF、U+3164 等 hutool 空白）读成 null，之后才按 Java String#trim 去首尾
	if str.IsBlank(text) {
		field.Set(reflect.Zero(field.Type()))
		return nil
	}
	text = javaTrim(text)
	parsed, err := parseLocalDateTime(text)
	if err != nil {
		// 日志只记字段路径与分类，不带原值
		return fmt.Errorf("字段 %s 的日期时间无法解析: %w", path, err)
	}
	field.Set(reflect.ValueOf(&parsed))
	return nil
}

// assignLocalDate LocalDate 字段（代码生成的 DATE 列），错误类型照 Jackson 2.21.4 LocalDateDeserializer（逐条对照
// Java 实跑的探针，见 json_localdate_test.go）：MismatchedInputException 由 GlobalExceptionHandler 转成 400「请求参数
// 类型错误:字段路径」（exception.TypeMismatch），其余 JsonMappingException（超出 int、日期不存在）按系统异常。
//   - 数组：空数组为 null；否则按 localDateArray 重放 Jackson 读取的记号序列，得到 [年,月,日] 时取服务时区那一天的零点
//     （详情与分页返回的格式，见 LocalDate）。
//   - 标量：JSON 浮点、布尔、对象是「Expected array or string」，400；字符串照 localDateString；JSON 整数保留毫秒
//     时间戳（Java 为纪元日，差异见 go/AGENTS.md 第 13 节），取它在服务时区的那一天的零点。
func assignLocalDate(field reflect.Value, value any, path string) error {
	items, isArray := value.([]any)
	if !isArray {
		var parsed *time.Time
		switch v := value.(type) {
		case nil:
		case string:
			date, err := localDateString(v, path)
			if err != nil {
				return err
			}
			parsed = date
		case stdjson.Number:
			if !isJSONInteger(v) {
				return exception.TypeMismatch(path)
			}
			millis, err := strconv.ParseInt(v.String(), 10, 64)
			if err != nil {
				return fmt.Errorf("字段 %s 的毫秒时间戳超出 Long 范围", path)
			}
			year, month, day := time.UnixMilli(millis).In(TimeZone()).Date()
			date, _ := startOfDay(year, month, day, TimeZone()) // 时间戳本身落在这一天，总有开始时刻
			parsed = &date
		default: // 布尔、对象
			return exception.TypeMismatch(path)
		}
		field.Set(reflect.ValueOf((*LocalDate)(parsed)))
		return nil
	}
	if len(items) == 0 {
		field.Set(reflect.Zero(field.Type()))
		return nil
	}
	year, month, day, err := localDateArray(items, path)
	if err != nil {
		return err
	}
	if year < -999_999_999 || year > 999_999_999 || month < 1 || month > 12 || day < 1 ||
		day > daysIn(year, time.Month(month)) {
		return fmt.Errorf("字段 %s 的日期不存在", path)
	}
	date, ok := startOfDay(year, time.Month(month), day, TimeZone())
	if !ok {
		return fmt.Errorf("字段 %s 的日期在服务时区不存在", path)
	}
	local := LocalDate(date)
	field.Set(reflect.ValueOf(&local))
	return nil
}

// localDateString LocalDateDeserializer（Jackson 2.21.4）的字符串分支，逐条对照 Java 探针（json_localdate_test.go 的
// TestLocalDateStringMatchesJava、date_query_test.go 的 TestLocalDateBodyMatchesJava）：先按 String.trim 去掉首尾
// U+0020 及以下的字符（全角空格不算），为空时为 null；长度超过 10 且第 11 个字符是 `T` 时按 ISO_LOCAL_DATE_TIME 取日期
// （默认的宽松模式下末尾的 `Z` 直接去掉、不换时区，日期即文本里的日期；只有开了 USE_TIME_ZONE_FOR_LENIENT_DATE_PARSING
// 才按 Instant.parse 换到上下文时区，yudao 没有开），时刻可省略秒、小数 0–9 位，时分秒按 STRICT 校验（24 时、60 秒
// 不合法），不接受数字时区；其余按 ISO_LOCAL_DATE（4 位年份，月日两位，2 月 30 日等不存在的日期不合法）。不合法时
// Jackson 为 InvalidFormatException，GlobalExceptionHandler 返回 400「请求参数类型错误:{去掉空白后的原文}」。结果是
// 该日期在服务时区的开始时刻（startOfDay：通常是零点，零点拨快的日子是跳变后的首个时刻）。
//
// 带符号的年份照 ISO_LOCAL_DATE 的 EXCEEDS_PAD 与 STRICT 校验：不合法（月日不存在、`-0000`、`+` 只带 4 位、超出
// ±999999999）同为 400；合法且在 1–9999 内的（`+02024-01-02`、`+002024-01-02`，只能是 `+` 加 5 位以上）即这一年的
// 普通日期（e642dfc 之前为系统异常）；合法而超出 1–9999 的（`-0001-01-01`、`+00000-01-01`、`+12000-01-02`）Java
// 接受，超出 MySQL DATE 的范围，这里按系统异常（不当作客户端格式错误）。
func localDateString(text, path string) (*time.Time, error) {
	text = strings.TrimFunc(text, func(r rune) bool { return r <= ' ' })
	if text == "" {
		return nil, nil
	}
	var match []string
	if len(text) > 10 && text[10] == 'T' {
		match = jacksonLocalDateTime.FindStringSubmatch(strings.TrimSuffix(text, "Z"))
	} else {
		match = isoLocalDate.FindStringSubmatch(text)
		if signed := signedYearDate.FindStringSubmatch(text); match == nil && signed != nil {
			year, _ := strconv.Atoi(signed[2])
			month, _ := strconv.Atoi(signed[3])
			day, _ := strconv.Atoi(signed[4])
			if signed[1] == "-" {
				year = -year
			}
			if (signed[1] == "+" && len(signed[2]) == 4) || (signed[1] == "-" && year == 0) || year < -999_999_999 ||
				year > 999_999_999 || month < 1 || month > 12 || day < 1 || day > daysIn(year, time.Month(month)) {
				return nil, exception.TypeMismatch(text)
			}
			if year < 1 || year > 9999 {
				return nil, fmt.Errorf("字段 %s 的日期年份超出 1–9999，不支持", path)
			}
			// `+` 加 5 位以上、在 1–9999 内（`+02024-01-02`）：Java 即这一年的普通日期，照常取服务时区的开始时刻
			match = []string{text, signed[2], signed[3], signed[4]}
		}
	}
	if match == nil {
		return nil, exception.TypeMismatch(text)
	}
	number := func(i int) int {
		n, _ := strconv.Atoi(match[i])
		return n
	}
	year, month, day := number(1), number(2), number(3)
	if month < 1 || month > 12 || day < 1 || day > daysIn(year, time.Month(month)) {
		return nil, exception.TypeMismatch(text)
	}
	if len(match) > 4 && (number(4) > 23 || number(5) > 59 || number(6) > 59) {
		return nil, exception.TypeMismatch(text)
	}
	date, ok := startOfDay(year, time.Month(month), day, TimeZone())
	if !ok {
		// 服务时区跳过整天（如 Pacific/Apia 的 2011-12-30）时没有这一天：同数组路径按系统异常（Java 接受），不挪到
		// 别的日期
		return nil, fmt.Errorf("字段 %s 的日期在服务时区不存在", path)
	}
	return &date, nil
}

var (
	// jacksonLocalDateTime ISO_LOCAL_DATE_TIME（LocalDateDeserializer 已确认第 11 个字符是大写 `T`）：秒可省略，
	// 小数 0–9 位（`10:20:30.` 合法，探针第 45、49 行）
	jacksonLocalDateTime = regexp.MustCompile(`^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.[0-9]{0,9})?)?$`)
	// signedYearDate 带符号的 4–10 位年份；EXCEEDS_PAD（正号须超过 4 位）、`-0000`、年份范围与月日由 localDateString
	// 校验
	signedYearDate = regexp.MustCompile(`^([-+])([0-9]{4,10})-([0-9]{2})-([0-9]{2})$`)
)

// localDateArray 重放 LocalDateDeserializer 对非空数组读取的记号：首个记号不是整数为 MismatchedInputException（400）；
// 是整数时 year = getIntValue()，month、day 各取 nextIntValue(-1)（下一个记号是整数才取值，否则为 -1，不回退），再要求
// 下一个记号是 END_ARRAY，不是为 MismatchedInputException（400，例如 [2000,1,2,3]、[2000,1]）；整数超出 int 为
// InputCoercionException（系统异常）。之后的年月日由调用方按 LocalDate.of 校验（系统异常）。
//
// 元素不足三个时 Jackson 会读过数组的结尾：字段在对象里，结尾之后是下一个成员名或 END_OBJECT（根对象之后为 EOF），
// 都不是整数也不是 END_ARRAY，按此处理（Java 实跑 [2000,1] 为「Unexpected token (END_OBJECT), expected END_ARRAY」）。
// 嵌套的数组、对象按 Jackson 的记号展开（[2000,[]] 的 month、day 分别读到内层的 START_ARRAY、END_ARRAY，再读到外层
// END_ARRAY，按 LocalDate.of(2000,-1,-1) 为系统异常）。
func localDateArray(items []any, path string) (year, month, day int, err error) {
	tokens := jsonTokens(items, nil)
	tokens = append(tokens, jsonToken{kind: tokenEndArray}, jsonToken{kind: tokenOther}, jsonToken{kind: tokenOther})
	intValue := func(t jsonToken) (int, error) {
		n, err := strconv.ParseInt(t.number.String(), 10, 32)
		if err != nil {
			return 0, fmt.Errorf("字段 %s 的日期数组元素超出 int 范围", path)
		}
		return int(n), nil
	}
	if tokens[0].kind != tokenInt {
		return 0, 0, 0, exception.TypeMismatch(path)
	}
	if year, err = intValue(tokens[0]); err != nil {
		return 0, 0, 0, err
	}
	next := func(t jsonToken) (int, error) {
		if t.kind != tokenInt {
			return -1, nil
		}
		return intValue(t)
	}
	if month, err = next(tokens[1]); err != nil {
		return 0, 0, 0, err
	}
	if day, err = next(tokens[2]); err != nil {
		return 0, 0, 0, err
	}
	if tokens[3].kind != tokenEndArray {
		return 0, 0, 0, exception.TypeMismatch(path)
	}
	return year, month, day, nil
}

type tokenKind int

const (
	tokenOther    tokenKind = iota // 不是整数也不是 END_ARRAY 的记号
	tokenInt                       // VALUE_NUMBER_INT（没有小数点和指数的数字）
	tokenEndArray                  // END_ARRAY
)

type jsonToken struct {
	kind   tokenKind
	number stdjson.Number
}

// jsonTokens 把解码后的 JSON 值按 Jackson 的记号顺序展开到 out：数组为 START_ARRAY、成员、END_ARRAY，对象为
// START_OBJECT、（成员名、值）…、END_OBJECT。对象成员的顺序不影响 localDateArray 的结果（它只看前四个记号，对象之后
// 紧跟的是成员名或 END_OBJECT，都不是整数或 END_ARRAY），所以按 map 的任意顺序展开。
func jsonTokens(values []any, out []jsonToken) []jsonToken {
	for _, value := range values {
		switch v := value.(type) {
		case stdjson.Number:
			if isJSONInteger(v) {
				out = append(out, jsonToken{kind: tokenInt, number: v})
			} else {
				out = append(out, jsonToken{kind: tokenOther})
			}
		case []any:
			out = append(out, jsonToken{kind: tokenOther})
			out = jsonTokens(v, out)
			out = append(out, jsonToken{kind: tokenEndArray})
		case map[string]any:
			out = append(out, jsonToken{kind: tokenOther})
			for _, member := range v {
				out = append(out, jsonToken{kind: tokenOther})
				out = jsonTokens([]any{member}, out)
			}
			out = append(out, jsonToken{kind: tokenOther})
		default: // 字符串、布尔、null
			out = append(out, jsonToken{kind: tokenOther})
		}
	}
	return out
}

var timestampPattern = regexp.MustCompile(`^-?\d+$`)

func parseLocalDateTime(text string) (time.Time, error) {
	loc := TimeZone()
	if timestampPattern.MatchString(text) {
		millis, err := strconv.ParseInt(text, 10, 64)
		if err != nil {
			return time.Time{}, errors.New("毫秒时间戳超出 Long 范围")
		}
		return time.UnixMilli(millis).In(loc), nil
	}
	if strings.Contains(text, "T") {
		return parseISODateTime(text, loc)
	}
	for _, layout := range []string{"2006-01-02 15:04:05", "2006-01-02 15:04", "2006-01-02", "2006/01/02 15:04:05", "2006/01/02"} {
		if parsed, err := time.ParseInLocation(layout, text, loc); err == nil {
			return parsed, nil
		}
	}
	return time.Time{}, fmt.Errorf("不支持的日期时间格式")
}

// isoOffsetSuffix ISO_DATE_TIME 在 ISO_LOCAL_DATE_TIME 之后的可选部分：偏移 ISO_OFFSET_ID（`Z`，解析不区分大小写；或
// `±HH:MM`、`±HH:MM:ss`，`+08`、`+0800` 不认），偏移之后才可带 `[区域名]`（区分大小写）。
var isoOffsetSuffix = regexp.MustCompile(`(?:([Zz])|([+-])([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)(?:\[([^\]]*)\])?$`)

// parseISODateTime TimestampLocalDateTimeDeserializer 的情况二：DateTimeFormatter.ISO_DATE_TIME.parseBest(Instant,
// LocalDateTime)。带偏移时得到 Instant，换成服务时区的墙上时间（LocalDateTimeUtil.of(Instant) 用 JVM 默认时区）；区域名
// 只校验（ZoneId.of 认得、区分大小写），时刻按偏移计算（Parsed#resolveInstant 有偏移时用偏移）。不带偏移时原样作为
// 墙上时间。偏移超过 ±18:00（ZoneOffset 的范围）、分秒超过 59、日期时刻不存在都是 DateTimeParseException（系统异常）。
func parseISODateTime(text string, loc *time.Location) (time.Time, error) {
	local, offsetSeconds, hasOffset := text, 0, false
	if m := isoOffsetSuffix.FindStringSubmatchIndex(text); m != nil {
		group := func(i int) string {
			if m[2*i] < 0 {
				return ""
			}
			return text[m[2*i]:m[2*i+1]]
		}
		local, hasOffset = text[:m[0]], true
		if group(1) == "" {
			hours, _ := strconv.Atoi(group(3))
			minutes, _ := strconv.Atoi(group(4))
			seconds := 0
			if group(5) != "" {
				seconds, _ = strconv.Atoi(group(5))
			}
			total := hours*3600 + minutes*60 + seconds
			if minutes > 59 || seconds > 59 || total > 18*3600 {
				return time.Time{}, errors.New("时区偏移超出 ±18:00")
			}
			if group(2) == "-" {
				total = -total
			}
			offsetSeconds = total
		}
		if m[12] >= 0 && !validZoneRegion(group(6)) {
			return time.Time{}, errors.New("区域名不合法")
		}
	}
	match := isoLocalDateTime.FindStringSubmatch(local)
	if match == nil {
		return time.Time{}, errors.New("不是 ISO-8601 日期时间")
	}
	if !hasOffset {
		wall, ok := dateTimeOf(match, loc)
		if !ok {
			return time.Time{}, errors.New("日期时刻不存在")
		}
		return wall, nil
	}
	// 按偏移直接取时刻，不经服务时区（墙上时间落在服务时区的夏令时间隙里也不挪动）
	instant, ok := dateTimeOf(match, time.FixedZone("", offsetSeconds))
	if !ok {
		return time.Time{}, errors.New("日期时刻不存在")
	}
	return instant.In(loc), nil
}

// zoneRegionPattern JDK ZoneRegion#checkName 的区域名格式。
var zoneRegionPattern = regexp.MustCompile(`^[A-Za-z][A-Za-z0-9~/._+-]+$`)

var zoneRegionCache sync.Map // 区域名 → bool

// validZoneRegion ZoneId.of(区域名) 能否成功：格式同 ZoneRegion、时区库里有这个名字且大小写一致（macOS 的
// /usr/share/zoneinfo 在不区分大小写的文件系统上，time.LoadLocation("utc") 也能打开，Java 不认）。
func validZoneRegion(name string) bool {
	if _, ok := zoneRegionCache.Load(name); ok {
		return true
	}
	if len(name) > 64 || !zoneRegionPattern.MatchString(name) || strings.Contains(name, "..") {
		return false
	}
	if _, err := time.LoadLocation(name); err != nil || !zoneNameExactCase(name) {
		return false
	}
	// 只缓存合法的名字（时区库里有限的几百个），不让任意输入撑大缓存
	zoneRegionCache.Store(name, true)
	return true
}

// zoneNameExactCase 系统时区目录里逐级按原大小写找得到 name；没有系统时区目录时（用 Go 自带的时区库，区分大小写）为 true。
func zoneNameExactCase(name string) bool {
	for _, root := range []string{"/usr/share/zoneinfo", "/usr/share/lib/zoneinfo", "/usr/lib/locale/TZ", "/etc/zoneinfo"} {
		if _, err := os.Stat(root); err != nil {
			continue
		}
		dir := root
		for _, part := range strings.Split(name, "/") {
			entries, err := os.ReadDir(dir)
			if err != nil {
				return false
			}
			found := false
			for _, entry := range entries {
				if entry.Name() == part {
					found = true
					break
				}
			}
			if !found {
				return false
			}
			dir = filepath.Join(dir, part)
		}
		return true
	}
	return true
}

// javaIntName 整数字段对应的 Java 类型名。
func javaIntName(bits int) string {
	if bits == 32 {
		return "Integer"
	}
	return "Long"
}

// isJSONInteger JSON 数字是否为整数字面量（没有小数点和指数）。
func isJSONInteger(number stdjson.Number) bool {
	return !strings.ContainsAny(number.String(), ".eE")
}

// jsonNumberToInt Jackson 默认 ACCEPT_FLOAT_AS_INT：整数字面量按原值；浮点字面量先按 double 与目标类型的
// 边界比较（ParserBase#convertNumberToInt/Long，未截断的值越界即报错，例如 Integer 收到 2147483647.5），再向零截断。
// Long 的上界按 double 是 2^63，等于它时与 Java `(long) d` 一样取 Long.MAX_VALUE。
func jsonNumberToInt(number stdjson.Number, bits int) (int64, error) {
	if isJSONInteger(number) {
		return strconv.ParseInt(number.String(), 10, bits)
	}
	f, err := strconv.ParseFloat(number.String(), 64)
	if err != nil {
		return 0, err
	}
	if bits == 32 {
		if f < math.MinInt32 || f > math.MaxInt32 {
			return 0, strconv.ErrRange
		}
		return int64(f), nil
	}
	upper := float64(math.MaxInt64) // 2^63
	if f < math.MinInt64 || f > upper {
		return 0, strconv.ErrRange
	}
	if f == upper {
		return math.MaxInt64, nil
	}
	return int64(f), nil
}

// javaTrim Java String#trim：只去掉首尾 <= U+0020 的字符（不去 U+00A0 等 Unicode 空白）。
func javaTrim(text string) string {
	return strings.TrimFunc(text, func(r rune) bool { return r <= ' ' })
}

// ParseJavaInt Java Integer.parseInt（bits 为 32）/ Long.parseLong（bits 为 64），规则见 parseJavaInt。
func ParseJavaInt(text string, bits int) (int64, bool) {
	return parseJavaInt(text, bits)
}

// JavaDigit Character.digit(char, 10)，见 javaDigit。
func JavaDigit(r rune) (int, bool) {
	return javaDigit(r)
}

// parseJavaInt Java Integer.parseInt / Long.parseLong（Jackson 字符串转整数最终走到这里）：可带一个正负号，
// 数字可以是 BMP 内任意 Unicode 十进制数字（Character.digit 按 char 判断，增补平面的数字不认），超出范围失败。
func parseJavaInt(text string, bits int) (int64, bool) {
	negative := false
	runes := []rune(text)
	if len(runes) > 0 && (runes[0] == '+' || runes[0] == '-') {
		negative = runes[0] == '-'
		runes = runes[1:]
	}
	if len(runes) == 0 {
		return 0, false
	}
	limit := uint64(1) << (bits - 1) // 负数可到 limit，正数到 limit-1
	var value uint64
	for _, r := range runes {
		digit, ok := javaDigit(r)
		if !ok {
			return 0, false
		}
		if value > (limit-uint64(digit))/10 {
			return 0, false
		}
		value = value*10 + uint64(digit)
	}
	if negative {
		return -int64(value-1) - 1, true
	}
	if value > limit-1 {
		return 0, false
	}
	return int64(value), true
}

// javaDigit Character.digit(char, 10)：BMP 内的 Unicode 十进制数字（Nd）。Nd 码位按 10 个一组连续排列，
// 数值取在所在连续段内的偏移对 10 取余。
func javaDigit(r rune) (int, bool) {
	if r >= '0' && r <= '9' {
		return int(r - '0'), true
	}
	if r > 0xFFFF || !unicode.Is(unicode.Nd, r) {
		return 0, false
	}
	start := r
	for start > 0 && unicode.Is(unicode.Nd, start-1) {
		start--
	}
	return int(r-start) % 10, true
}

// Checker 由 DTO 实现，对应 Java VO 上的 @AssertTrue 属性校验；返回首个不满足的文案，全部通过时返回空串。
type Checker interface {
	Check() string
}

var (
	validate     *validator.Validate
	validateOnce sync.Once
	patternMu    sync.Mutex
	patterns     = map[string]*regexp.Regexp{}
)

// RegisterPattern 登记一个命名的正则校验，DTO 在 validate 标签里用该名字，对应 Java @Pattern。
// 空值视为通过（与 @Pattern 对 null 的处理一致；空串仍按正则判断）。
func RegisterPattern(name, expression string) {
	re := regexp.MustCompile(expression)
	patternMu.Lock()
	defer patternMu.Unlock()
	patterns[name] = re
	if err := validatorInstance().RegisterValidation(name, func(fl validator.FieldLevel) bool {
		return re.MatchString(fl.Field().String())
	}); err != nil {
		panic(err)
	}
}

// MatchPattern 用已登记的正则判断参数值，供 @RequestParam 上的 @Pattern 使用。
func MatchPattern(name, value string) bool {
	patternMu.Lock()
	re := patterns[name]
	patternMu.Unlock()
	return re != nil && re.MatchString(value)
}

func validatorInstance() *validator.Validate {
	validateOnce.Do(func() {
		validate = validator.New(validator.WithRequiredStructEnabled())
		for name, fn := range map[string]validator.Func{
			"length": validateLength,
			"email":  validateEmail,
			"mobile": validateMobile,
			"url":    validateURL,
		} {
			if err := validate.RegisterValidation(name, fn); err != nil {
				panic(err)
			}
		}
		// notblank、notempty 要在 nil 指针上也执行（@NotBlank、@NotEmpty 对 null 不通过）
		for name, fn := range map[string]validator.Func{"notblank": validateNotBlank, "notempty": validateNotEmpty} {
			if err := validate.RegisterValidation(name, fn, true); err != nil {
				panic(err)
			}
		}
	})
	return validate
}

// stringOf 取字段的字符串值；nil 指针返回 ok=false。
func stringOf(fl validator.FieldLevel) (string, bool) {
	field := fl.Field()
	for field.Kind() == reflect.Pointer {
		if field.IsNil() {
			return "", false
		}
		field = field.Elem()
	}
	if field.Kind() != reflect.String {
		return "", false
	}
	return field.String(), true
}

// validateNotBlank Hibernate @NotBlank：非 null，按 Java String#trim 去掉首尾 <= U+0020 后不为空。
func validateNotBlank(fl validator.FieldLevel) bool {
	value, ok := stringOf(fl)
	return ok && javaTrim(value) != ""
}

// validateNotEmpty Hibernate @NotEmpty：字符串非 null 且长度大于 0；集合非 null 且有元素。
func validateNotEmpty(fl validator.FieldLevel) bool {
	field := fl.Field()
	switch field.Kind() {
	case reflect.Slice, reflect.Map:
		return !field.IsNil() && field.Len() > 0
	}
	value, ok := stringOf(fl)
	return ok && value != ""
}

// emailLocal、emailDomain 对应 Hibernate Validator 8 EmailValidator / AbstractEmailValidator 的正则（不区分大小写）。
var (
	emailLocal  = regexp.MustCompile(`(?i)^(?:[a-z0-9!#$%&'*+/=?^_` + "`" + `{|}~\x{0080}-\x{FFFF}-]+|"(?:[a-z0-9!#$%&'*.(),<>\[\]:;  @+/=?^_` + "`" + `{|}~\x{0080}-\x{FFFF}-]|\\\\|\\")+")(?:\.(?:[a-z0-9!#$%&'*+/=?^_` + "`" + `{|}~\x{0080}-\x{FFFF}-]+|"(?:[a-z0-9!#$%&'*.(),<>\[\]:;  @+/=?^_` + "`" + `{|}~\x{0080}-\x{FFFF}-]|\\\\|\\")+"))*$`)
	emailDomain = regexp.MustCompile(`(?i)^(?:[a-z\x{0080}-\x{FFFF}0-9!#$%&'*+/=?^_` + "`" + `{|}~]-*)*[a-z\x{0080}-\x{FFFF}0-9!#$%&'*+/=?^_` + "`" + `{|}~]+(?:\.(?:[a-z\x{0080}-\x{FFFF}0-9!#$%&'*+/=?^_` + "`" + `{|}~]-*)*[a-z\x{0080}-\x{FFFF}0-9!#$%&'*+/=?^_` + "`" + `{|}~]+)*$`)
	// emailIP 方括号里的 IP 地址，照 DomainNameUtil 的 IP_DOMAIN、IP_V6_DOMAIN：`[1.2.3.4]`、`[IPv6:::1]`
	emailIP = regexp.MustCompile(`(?i)^\[(?:[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|IPv6:(?:` +
		`(?:[0-9a-fA-F]{1,4}:){7,7}[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,7}:|(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F]{1,4}|` +
		`(?:[0-9a-fA-F]{1,4}:){1,5}(?::[0-9a-fA-F]{1,4}){1,2}|(?:[0-9a-fA-F]{1,4}:){1,4}(?::[0-9a-fA-F]{1,4}){1,3}|(?:[0-9a-fA-F]{1,4}:){1,3}(?::[0-9a-fA-F]{1,4}){1,4}|` +
		`(?:[0-9a-fA-F]{1,4}:){1,2}(?::[0-9a-fA-F]{1,4}){1,5}|[0-9a-fA-F]{1,4}:(?:(?::[0-9a-fA-F]{1,4}){1,6})|:(?:(?::[0-9a-fA-F]{1,4}){1,7}|:)|` +
		`fe80:(?::[0-9a-fA-F]{0,4}){0,4}%[0-9a-zA-Z]{1,}|::(?:ffff(:0{1,4}){0,1}:){0,1}(?:(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])|(?:[0-9a-fA-F]{1,4}:){1,4}:(?:(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])))\]$`)
)

// validateEmail Hibernate @Email：空值通过；按最后一个 @ 拆成本地部分（不超过 64）与域名（不超过 255，单段不超过 63）。
func validateEmail(fl validator.FieldLevel) bool {
	value, ok := stringOf(fl)
	if !ok || value == "" {
		return true
	}
	at := strings.LastIndex(value, "@")
	if at < 0 {
		return false
	}
	local, domain := value[:at], value[at+1:]
	if utf16Length(local) > 64 || !emailLocal.MatchString(local) {
		return false
	}
	if domain == "" || strings.HasSuffix(domain, ".") || utf16Length(domain) > 255 {
		return false
	}
	for _, label := range strings.Split(domain, ".") {
		if utf16Length(label) > 63 {
			return false
		}
	}
	return emailDomain.MatchString(domain) || emailIP.MatchString(domain)
}

// mobilePattern yudao ValidationUtils.PATTERN_MOBILE。
var mobilePattern = regexp.MustCompile(`^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])|(?:9[0-3,5-9]))\d{8}$`)

// validateMobile yudao @Mobile：空值通过，否则须匹配手机号正则。
func validateMobile(fl validator.FieldLevel) bool {
	value, ok := stringOf(fl)
	if !ok || value == "" {
		return true
	}
	return strings.TrimSpace(value) != "" && mobilePattern.MatchString(value)
}

// validateURL Hibernate @URL：空值通过，否则须能按 java.net.URL 解析（见 javaURLValid）。
func validateURL(fl validator.FieldLevel) bool {
	value, ok := stringOf(fl)
	if !ok || value == "" {
		return true
	}
	return javaURLValid(value)
}

// validateLength 对应 Hibernate Validator `@Length(min, max)`，标签写成 `length=最小-最大`。
// 长度按 Java String#length 的 UTF-16 码元计算（增补平面字符如 emoji 算 2），不同于 validator 内置
// min/max 按 rune 计数。
func validateLength(fl validator.FieldLevel) bool {
	low, high, ok := strings.Cut(fl.Param(), "-")
	if !ok {
		panic(fmt.Sprintf("length 标签格式应为 最小-最大，实际是 %q", fl.Param()))
	}
	minLength, errMin := strconv.Atoi(low)
	maxLength, errMax := strconv.Atoi(high)
	if errMin != nil || errMax != nil {
		panic(fmt.Sprintf("length 标签格式应为 最小-最大，实际是 %q", fl.Param()))
	}
	length := utf16Length(fl.Field().String())
	return length >= minLength && length <= maxLength
}

// utf16Length Java String#length：UTF-16 码元个数。
func utf16Length(text string) int {
	length := 0
	for _, r := range text {
		length += utf16.RuneLen(r)
	}
	return length
}

// Validate 按字段声明顺序校验，取第一个失败字段的文案；文案写在字段的 `msg` 标签里，格式为
// `规则=文案;规则=文案`。多个字段同时违规时 Java 不保证取哪一条，这里固定取声明顺序的第一个。
func Validate(dst any) error {
	if err := validatorInstance().Struct(dst); err != nil {
		var errs validator.ValidationErrors
		if !errors.As(err, &errs) || len(errs) == 0 {
			return fmt.Errorf("校验请求失败: %w", err)
		}
		first := errs[0]
		return exception.InvalidParam(messageOf(reflect.TypeOf(dst), first))
	}
	if checker, ok := dst.(Checker); ok {
		if message := checker.Check(); message != "" {
			return exception.InvalidParam(message)
		}
	}
	return nil
}

// nullSafeRules 对 null 也执行的规则（@NotNull、@NotBlank、@NotEmpty）；其余规则对 null 视为通过。
var nullSafeRules = map[string]bool{"required": true, "notblank": true, "notempty": true}

// Violations 对应 ValidationUtils#validate 抛出的 ConstraintViolationException#getMessage：逐个规则校验，每条违规写成
// `字段: 文案`，用 `, ` 连接，全部通过时为空串。字段按声明顺序（json 名）、同字段按 validate 标签里的顺序（Java 为
// HashSet 顺序，不确定）。只支持一层结构体与逗号分隔的简单规则（不支持 dive、`|`），不含 Checker 的 @AssertTrue。
func Violations(dst any) string {
	value := reflect.Indirect(reflect.ValueOf(dst))
	dstType := value.Type()
	var parts []string
	for i := 0; i < dstType.NumField(); i++ {
		field := dstType.Field(i)
		tag := field.Tag.Get("validate")
		if tag == "" {
			continue
		}
		name, _, _ := strings.Cut(field.Tag.Get("json"), ",")
		if name == "" {
			name = field.Name
		}
		current := value.Field(i)
		isNil := current.Kind() == reflect.Pointer && current.IsNil()
		for _, rule := range strings.Split(tag, ",") {
			ruleName, _, _ := strings.Cut(rule, "=")
			if ruleName == "omitnil" || ruleName == "omitempty" || (isNil && !nullSafeRules[ruleName]) {
				continue
			}
			err := validatorInstance().Var(current.Interface(), rule)
			var errs validator.ValidationErrors
			if err == nil {
				continue
			}
			if !errors.As(err, &errs) || len(errs) == 0 {
				panic(fmt.Sprintf("校验规则 %q 执行失败: %v", rule, err))
			}
			parts = append(parts, name+": "+ruleMessage(field, ruleName))
		}
	}
	return strings.Join(parts, ", ")
}

// ruleMessage 字段 msg 标签里某个规则的文案。
func ruleMessage(field reflect.StructField, rule string) string {
	for _, item := range strings.Split(field.Tag.Get("msg"), ";") {
		tag, message, found := strings.Cut(item, "=")
		if found && strings.TrimSpace(tag) == rule {
			return message
		}
	}
	return rule
}

func messageOf(dstType reflect.Type, fieldError validator.FieldError) string {
	for dstType.Kind() == reflect.Pointer {
		dstType = dstType.Elem()
	}
	// dive 校验集合成员时字段名带下标（如 RedirectURIs[0]），文案取集合字段的 msg 标签（Java 写在类型参数上的约束）
	name, _, _ := strings.Cut(fieldError.StructField(), "[")
	field, ok := dstType.FieldByName(name)
	if ok {
		for _, item := range strings.Split(field.Tag.Get("msg"), ";") {
			tag, message, found := strings.Cut(item, "=")
			if found && strings.TrimSpace(tag) == fieldError.Tag() {
				return message
			}
		}
	}
	return fmt.Sprintf("%s %s", fieldError.Field(), fieldError.Tag())
}

// RequestParam 对应 Java `@RequestParam(name) String` 的必填参数：按 Params 读取（多个值用 `,` 连接，`name` 不存在时
// 回退 `name[]`），缺失时报「请求参数缺失:name」。参数存在但为空串时照常返回空串（Spring 只在参数缺失时报错）。
func RequestParam(c *gin.Context, name string) (string, error) {
	return ParamsOf(c).RequiredString(name)
}

// Parameter 对应 Servlet `request.getParameter(name)`：先取查询串，再取请求体里的参数（POST 的
// `application/x-www-form-urlencoded` 表单体，或任何方法的 multipart 文本字段，见 bodyParameters），
// 同名时查询串优先（Tomcat 先合并查询串参数）。
func Parameter(c *gin.Context, name string) (string, bool) {
	if values, ok := c.Request.URL.Query()[name]; ok && len(values) > 0 {
		return values[0], true
	}
	if values, ok := bodyParameters(c)[name]; ok && len(values) > 0 {
		return values[0], true
	}
	return "", false
}
