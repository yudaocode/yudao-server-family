package excel

import (
	"context"
	"fmt"
	"strconv"
)

// DictData 字典数据的值与标签。
type DictData struct {
	Value string
	Label string
}

// DictAPI Java DictDataCommonApi#getDictDataList：某个字典类型的全部数据（含停用），按 sort 排序（同 sort 保持查询顺序）。
// system 实现，infra 的导出经它取字典。
type DictAPI interface {
	GetDictDataList(ctx context.Context, dictType string) ([]DictData, error)
}

// Dicts 一次导出或导入内的字典（DictConvert 经 DictFrameworkUtils 取数）。Java 按字典类型缓存 1 分钟，这里每次
// 请求现查、请求内复用，改字典后立即生效。
type Dicts struct {
	ctx   context.Context
	api   DictAPI
	cache map[string][]DictData
}

// NewDicts 新建请求内的字典查找。
func NewDicts(ctx context.Context, api DictAPI) *Dicts {
	return &Dicts{ctx: ctx, api: api, cache: map[string][]DictData{}}
}

func (d *Dicts) list(dictType string) ([]DictData, error) {
	if list, ok := d.cache[dictType]; ok {
		return list, nil
	}
	list, err := d.api.GetDictDataList(d.ctx, dictType)
	if err != nil {
		return nil, err
	}
	d.cache[dictType] = list
	return list, nil
}

// Cell DictConvert#convertToExcelData：找不到标签时写空串文本，否则写第一条值相同的数据的标签。值为 null 时
// Fesod 不调用转换器（DictConvert 不是 NullableObjectConverter），为空单元格。value 是字段值（整数、布尔、字符串
// 或它们的指针），按 String#valueOf 与字典值比较。
func (d *Dicts) Cell(dictType string, value any) (Cell, error) {
	text, ok := javaString(value)
	if !ok {
		return Cell{}, nil
	}
	list, err := d.list(dictType)
	if err != nil {
		return Cell{}, err
	}
	for _, data := range list {
		if data.Value == text {
			return Text(data.Label), nil
		}
	}
	return Text(""), nil
}

// Int DictConvert#convertToJavaData（Integer 字段）：按标签找第一条数据的值再转成整数；label 为 nil 或找不到时为 nil。
// 值不是整数时报错（hutool Convert 抛异常，Java 按系统异常响应）。
func (d *Dicts) Int(dictType string, label *string) (*int, error) {
	if label == nil {
		return nil, nil
	}
	list, err := d.list(dictType)
	if err != nil {
		return nil, err
	}
	for _, data := range list {
		if data.Label != *label {
			continue
		}
		value, err := strconv.Atoi(data.Value)
		if err != nil {
			return nil, fmt.Errorf("字典 %s 的值 %q 不能转换为 Integer", dictType, data.Value)
		}
		return &value, nil
	}
	return nil, nil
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
