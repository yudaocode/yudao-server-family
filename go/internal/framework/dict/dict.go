// Package dict 字典数据的查找，对应 Java 的 DictFrameworkUtils：按字典类型取数据，值与标签互查。
// 数据由 system 实现 DictAPI 提供；Excel 的字典列（excel.DictCell、excel.DictInt）经它取数。
package dict

import "context"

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

// ParseLabel DictFrameworkUtils#parseDictDataLabel：第一条值等于 value 的数据的标签；找不到时 ok 为 false。
func (d *Dicts) ParseLabel(dictType, value string) (label string, ok bool, err error) {
	list, err := d.list(dictType)
	if err != nil {
		return "", false, err
	}
	for _, data := range list {
		if data.Value == value {
			return data.Label, true, nil
		}
	}
	return "", false, nil
}

// ParseValue DictFrameworkUtils#parseDictDataValue：第一条标签等于 label 的数据的值；找不到时 ok 为 false。
func (d *Dicts) ParseValue(dictType, label string) (value string, ok bool, err error) {
	list, err := d.list(dictType)
	if err != nil {
		return "", false, err
	}
	for _, data := range list {
		if data.Label == label {
			return data.Value, true, nil
		}
	}
	return "", false, nil
}
