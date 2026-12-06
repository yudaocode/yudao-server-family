package notify

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"strings"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/javajson"
)

// paramsPattern NotifyTemplateServiceImpl.PATTERN_PARAMS `\{(.*?)}`：预编译的 Pattern 不带 DOTALL，`.` 不匹配 Java 的行终止符
// \n、\r、U+0085、U+2028、U+2029（\t、\v 等其它控制字符照常匹配；NotifyProbe 实跑）。
var paramsPattern = regexp.MustCompile(`\{([^\n\r\x{85}\x{2028}\x{2029}]*?)}`)

// ParseTemplateContentParams NotifyTemplateServiceImpl#parseTemplateContentParams：按出现顺序取出全部参数名（可重复）。
func ParseTemplateContentParams(content string) []string {
	params := []string{}
	for _, match := range paramsPattern.FindAllStringSubmatch(content, -1) {
		params = append(params, match[1])
	}
	return params
}

// FormatContent NotifyTemplateServiceImpl#formatNotifyTemplateContent（Hutool 5.8.48 StrUtil.format(template, map)）：
// 参数为 null 或空时原样返回；否则按 Map 的顺序逐个把 `{键}` 全部替换成值的 Java toString，值为 null 的键跳过。替换是
// 依次进行的，前面替换进去的文本里的 `{键}` 也会被后面的键替换。
func FormatContent(content string, params javajson.Value) string {
	if params.Kind() != javajson.Object {
		return content
	}
	for _, key := range params.Keys() {
		value := params.Get(key)
		if value.IsNull() {
			continue
		}
		content = strings.ReplaceAll(content, "{"+key+"}", value.JavaString())
	}
	return content
}

// encodeParams 模板参数名列表写库（JacksonTypeHandler，`List<String>` 写成 JSON 数组）。
func encodeParams(params []string) string {
	var builder strings.Builder
	builder.WriteByte('[')
	for i, param := range params {
		if i > 0 {
			builder.WriteByte(',')
		}
		javajson.WriteString(&builder, param)
	}
	builder.WriteByte(']')
	return builder.String()
}

var errParamsNotStrings = errors.New("system_notify_template.params 不是字符串数组")

// decodeParams 读取模板参数名列表（JacksonTypeHandler，`List<String>`）：NULL 与空白文本（AbstractJsonTypeHandler 按
// MyBatis-Plus StringUtils.isBlank，即 Character.isWhitespace）为 null。成员按 Jackson StringDeserializer（固定 Jackson
// 实跑，output/go/jackson-list-string.Dz7pEG）：字符串原样，数字取输入里的原文、布尔为 true/false，null 保留为 nil；
// 对象与数组报错。只读第一个根值，其后的文本或第二个根值忽略（JsonUtils 的 ObjectMapper 没有开启
// FAIL_ON_TRAILING_TOKENS，Jackson 2.21.4 实跑见 output/opus-go.tv8f3W/p1-c-notice-notify-audit/jackson-trailing.bxMzOu）。
// 经接口写入的列总是字符串数组，其它写法只来自历史或导入的数据。
func decodeParams(text *string) ([]*string, error) {
	if text == nil || !db.HasText(*text) {
		return nil, nil
	}
	value, err := javajson.Parse([]byte(*text), 0)
	if err != nil {
		return nil, err
	}
	if value.IsNull() {
		return nil, nil
	}
	if value.Kind() != javajson.Array {
		return nil, errParamsNotStrings
	}
	// 数字的原文（Jackson getValueAsString 取输入文本，如 1.0、1E5）：javajson 只保留数值，另按标准库取第一个根值
	// 各成员的原文（Decode 只读一个值，同 javajson.Parse 不看其后的文本）
	var raw []json.RawMessage
	if err := json.NewDecoder(strings.NewReader(*text)).Decode(&raw); err != nil || len(raw) != value.Len() {
		return nil, errParamsNotStrings
	}
	params := make([]*string, 0, value.Len())
	for i := 0; i < value.Len(); i++ {
		item := value.Index(i)
		var param string
		switch item.Kind() {
		case javajson.Null:
			params = append(params, nil)
			continue
		case javajson.Object, javajson.Array:
			return nil, errParamsNotStrings
		case javajson.String, javajson.Bool:
			param = item.JavaString()
		default:
			param = string(bytes.TrimSpace(raw[i]))
		}
		params = append(params, &param)
	}
	return params, nil
}

// decodeTemplateParams 读取站内信的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。
func decodeTemplateParams(text *string) (javajson.Value, error) {
	if text == nil || !db.HasText(*text) {
		return javajson.Value{}, nil
	}
	value, err := javajson.Parse([]byte(*text), 0)
	if err != nil {
		return javajson.Value{}, err
	}
	if !value.IsNull() && value.Kind() != javajson.Object {
		return javajson.Value{}, errors.New("system_notify_message.template_params 不是 JSON 对象")
	}
	return value, nil
}

// ParamList 模板参数名列表的响应（`List<String>`，字符串按 Jackson 转义，null 成员写 null）。
type ParamList []*string

// MarshalJSON nil 为 null。
func (l ParamList) MarshalJSON() ([]byte, error) {
	if l == nil {
		return []byte("null"), nil
	}
	var builder strings.Builder
	builder.WriteByte('[')
	for i, param := range l {
		if i > 0 {
			builder.WriteByte(',')
		}
		if param == nil {
			builder.WriteString("null")
		} else {
			javajson.WriteString(&builder, *param)
		}
	}
	builder.WriteByte(']')
	return []byte(builder.String()), nil
}
