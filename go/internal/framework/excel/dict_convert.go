package excel

import (
	"fmt"
	"strconv"

	"yudao-server-family/go/internal/framework/dict"
)

// DictCell DictConvert#convertToExcelData：找不到标签时写空串文本，否则写第一条值相同的数据的标签。值为 null 时
// Fesod 不调用转换器（DictConvert 不是 NullableObjectConverter），为空单元格。value 是字段值（整数、布尔、字符串
// 或它们的指针），按 String#valueOf 与字典值比较。
func DictCell(dicts *dict.Dicts, dictType string, value any) (Cell, error) {
	text, ok := javaString(value)
	if !ok {
		return Cell{}, nil
	}
	label, _, err := dicts.ParseLabel(dictType, text)
	if err != nil {
		return Cell{}, err
	}
	return Text(label), nil
}

// DictInt DictConvert#convertToJavaData（Integer 字段）：按标签找第一条数据的值再转成整数；label 为 nil 或找不到时为 nil。
// 值不是整数时报错（hutool Convert 抛异常，Java 按系统异常响应）。
func DictInt(dicts *dict.Dicts, dictType string, label *string) (*int, error) {
	if label == nil {
		return nil, nil
	}
	text, ok, err := dicts.ParseValue(dictType, *label)
	if err != nil || !ok {
		return nil, err
	}
	value, err := strconv.Atoi(text)
	if err != nil {
		return nil, fmt.Errorf("字典 %s 的值 %q 不能转换为 Integer", dictType, text)
	}
	return &value, nil
}

// javaString String#valueOf；nil 与 nil 指针返回 false。
func javaString(value any) (string, bool) {
	switch v := value.(type) {
	case nil:
		return "", false
	case string:
		return v, true
	case *string:
		if v == nil {
			return "", false
		}
		return *v, true
	case bool:
		return strconv.FormatBool(v), true
	case *bool:
		if v == nil {
			return "", false
		}
		return strconv.FormatBool(*v), true
	case int:
		return strconv.Itoa(v), true
	case *int:
		if v == nil {
			return "", false
		}
		return strconv.Itoa(*v), true
	case int8:
		return strconv.Itoa(int(v)), true
	case *int8:
		if v == nil {
			return "", false
		}
		return strconv.Itoa(int(*v)), true
	case int16:
		return strconv.Itoa(int(v)), true
	case *int16:
		if v == nil {
			return "", false
		}
		return strconv.Itoa(int(*v)), true
	case int32:
		return strconv.Itoa(int(v)), true
	case *int32:
		if v == nil {
			return "", false
		}
		return strconv.Itoa(int(*v)), true
	case int64:
		return strconv.FormatInt(v, 10), true
	case *int64:
		if v == nil {
			return "", false
		}
		return strconv.FormatInt(*v, 10), true
	default:
		panic(fmt.Sprintf("字典列不支持的字段类型 %T", value))
	}
}
