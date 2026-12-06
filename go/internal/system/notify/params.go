package notify

import (
	"errors"
	"regexp"
	"strings"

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

// decodeParams 读取模板参数名列表：NULL 与空白文本为 null（AbstractJsonTypeHandler 对 isBlank 的文本返回 null）。
func decodeParams(text *string) ([]string, error) {
	if text == nil || strings.TrimSpace(*text) == "" {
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
	params := make([]string, 0, value.Len())
	for i := 0; i < value.Len(); i++ {
		item := value.Index(i)
		if item.Kind() != javajson.String {
			return nil, errParamsNotStrings
		}
		params = append(params, item.JavaString())
	}
	return params, nil
}

// decodeTemplateParams 读取站内信的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。
func decodeTemplateParams(text *string) (javajson.Value, error) {
	if text == nil || strings.TrimSpace(*text) == "" {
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

// ParamList 模板参数名列表的响应（`List<String>`，字符串按 Jackson 转义）。
type ParamList []string

// MarshalJSON nil 为 null。
func (l ParamList) MarshalJSON() ([]byte, error) {
	if l == nil {
		return []byte("null"), nil
	}
	return []byte(encodeParams(l)), nil
}
