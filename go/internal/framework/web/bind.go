package web

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"mime"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"sync"

	"github.com/gin-gonic/gin"
	"github.com/go-playground/validator/v10"

	"yudao-server-family/go/internal/framework/exception"
)

// maxBodyBytes 请求体上限，超出时按读取失败处理。
const maxBodyBytes = 32 << 20

// BindJSON 对应 Java `@RequestBody @Valid`：要求 JSON 内容类型，按固定 Java DTO 的字段类型做 Jackson 默认的
// 标量转换，再按字段声明顺序校验。dst 必须是结构体指针，字段用 `json` 标签命名。
//
// 已对照的 Jackson 行为（固定基线 Jackson 2.21.4）：
//   - String 字段：字符串原样保留（含空串）；数字、布尔转成文本；对象、数组报「请求参数类型错误:字段」。
//   - Integer/Long 字段（*int32、*int64 等）：数字取整（浮点向零截断）；数字字符串转数值；空串视为 null；
//     非数字字符串报「请求参数类型错误:原值」；布尔、对象、数组报「请求参数类型错误:字段」。
//   - Boolean 字段：布尔；"true"/"false" 字符串；空串视为 null；数字非 0 为 true。
//   - 未知字段忽略（Spring Boot 关闭 FAIL_ON_UNKNOWN_PROPERTIES）。
//   - 请求体为空或为 null：「请求参数类型错误: request body 缺失」；JSON 语法错误按系统异常（Java 落入兜底处理）。
func BindJSON(c *gin.Context, dst any) error {
	contentType := c.GetHeader("Content-Type")
	if !isJSON(contentType) {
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

func isJSON(contentType string) bool {
	mediaType, _, err := mime.ParseMediaType(contentType)
	if err != nil {
		return false
	}
	return mediaType == "application/json" || (strings.HasPrefix(mediaType, "application/") && strings.HasSuffix(mediaType, "+json"))
}

// DecodeJSON 按 BindJSON 的规则把 JSON 对象解析进结构体，不做校验。
func DecodeJSON(body []byte, dst any) error {
	if len(bytes.TrimSpace(body)) == 0 {
		if len(body) == 0 {
			return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
		}
		return exception.TypeMismatch("")
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	var raw any
	if err := decoder.Decode(&raw); err != nil {
		return fmt.Errorf("解析 JSON 请求体失败: %w", err)
	}
	if decoder.More() {
		return fmt.Errorf("解析 JSON 请求体失败: 根值之后还有内容")
	}
	if raw == nil {
		return exception.Of(exception.BadRequest.Code, "请求参数类型错误: request body 缺失")
	}
	object, ok := raw.(map[string]any)
	if !ok {
		return exception.TypeMismatch("")
	}
	target := reflect.ValueOf(dst)
	if target.Kind() != reflect.Pointer || target.Elem().Kind() != reflect.Struct {
		return fmt.Errorf("BindJSON 的目标必须是结构体指针，实际是 %T", dst)
	}
	return decodeStruct(object, target.Elem())
}

func decodeStruct(object map[string]any, target reflect.Value) error {
	structType := target.Type()
	for i := 0; i < structType.NumField(); i++ {
		field := structType.Field(i)
		name := jsonName(field)
		if name == "" {
			continue
		}
		value, present := object[name]
		if !present {
			continue
		}
		if err := assign(target.Field(i), value, name); err != nil {
			return err
		}
	}
	return nil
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

// assign 按目标类型转换一个 JSON 值。
func assign(field reflect.Value, value any, path string) error {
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

// assignScalar 返回 isNull=true 表示按 Jackson 规则得到 null（例如数值字段收到空串）。
func assignScalar(field reflect.Value, value any, path string) (bool, error) {
	switch field.Kind() {
	case reflect.String:
		switch v := value.(type) {
		case string:
			field.SetString(v)
		case json.Number:
			field.SetString(v.String())
		case bool:
			field.SetString(strconv.FormatBool(v))
		default:
			return false, exception.TypeMismatch(path)
		}
		return false, nil
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		var number json.Number
		switch v := value.(type) {
		case json.Number:
			number = v
		case string:
			text := strings.TrimSpace(v)
			if text == "" {
				return true, nil
			}
			if _, err := strconv.ParseFloat(text, 64); err != nil {
				return false, exception.TypeMismatch(v)
			}
			number = json.Number(text)
		default:
			return false, exception.TypeMismatch(path)
		}
		n, ok := toInt(number, field.Type().Bits())
		if !ok {
			return false, exception.TypeMismatch(path)
		}
		field.SetInt(n)
		return false, nil
	case reflect.Bool:
		switch v := value.(type) {
		case bool:
			field.SetBool(v)
		case string:
			switch strings.TrimSpace(v) {
			case "":
				return true, nil
			case "true", "True", "TRUE":
				field.SetBool(true)
			case "false", "False", "FALSE":
				field.SetBool(false)
			default:
				return false, exception.TypeMismatch(v)
			}
		case json.Number:
			f, err := v.Float64()
			if err != nil {
				return false, exception.TypeMismatch(path)
			}
			field.SetBool(f != 0)
		default:
			return false, exception.TypeMismatch(path)
		}
		return false, nil
	default:
		return false, fmt.Errorf("BindJSON 不支持字段 %s 的类型 %s", path, field.Type())
	}
}

// toInt Jackson 默认允许浮点转整数（向零截断），超出目标范围时失败。
func toInt(number json.Number, bits int) (int64, bool) {
	if n, err := strconv.ParseInt(number.String(), 10, 64); err == nil {
		return n, fitsBits(n, bits)
	}
	f, err := strconv.ParseFloat(number.String(), 64)
	if err != nil || math.IsNaN(f) || math.IsInf(f, 0) {
		return 0, false
	}
	truncated := math.Trunc(f)
	if truncated < math.MinInt64 || truncated >= math.MaxInt64 {
		return 0, false
	}
	n := int64(truncated)
	return n, fitsBits(n, bits)
}

func fitsBits(n int64, bits int) bool {
	if bits >= 64 {
		return true
	}
	limit := int64(1) << (bits - 1)
	return n >= -limit && n < limit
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
	})
	return validate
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

func messageOf(dstType reflect.Type, fieldError validator.FieldError) string {
	for dstType.Kind() == reflect.Pointer {
		dstType = dstType.Elem()
	}
	field, ok := dstType.FieldByName(fieldError.StructField())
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

// RequestParam 对应 Java `@RequestParam(name)` 的必填参数：从查询串或表单体读取，缺失时报「请求参数缺失:name」。
// 参数存在但为空串时照常返回空串（Spring 只在参数缺失时报错）。
func RequestParam(c *gin.Context, name string) (string, error) {
	if err := c.Request.ParseForm(); err != nil {
		return "", exception.MissingParam(name)
	}
	values, ok := c.Request.Form[name]
	if !ok || len(values) == 0 {
		return "", exception.MissingParam(name)
	}
	return values[0], nil
}
