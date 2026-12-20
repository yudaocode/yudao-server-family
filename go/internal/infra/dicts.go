package infra

import (
	"context"
	"errors"

	"yudao-server-family/go/internal/framework/dict"
)

// lateDicts 导出 Excel 的字典列用的字典数据（Java DictDataApi）：字典在 system 模块，system 在 infra 之后装配，
// 由 app 在对外服务前经 SetDictAPI 注入。
type lateDicts struct{ api dict.DictAPI }

func (d *lateDicts) GetDictDataList(ctx context.Context, dictType string) ([]dict.DictData, error) {
	if d.api == nil {
		return nil, errors.New("infra 模块未注入字典数据接口")
	}
	return d.api.GetDictDataList(ctx, dictType)
}

// SetDictAPI 注入字典数据接口（system 的字典），只在对外服务之前调用。
func (m *Module) SetDictAPI(api dict.DictAPI) {
	m.dicts.api = api
}
