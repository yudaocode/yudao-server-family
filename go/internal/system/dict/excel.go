package dict

import (
	"context"

	"github.com/gin-gonic/gin"

	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
)

// system 的字典类型（system 模块 DictTypeConstants），导出与导入的字典列用。
const (
	TypeCommonStatus     = "common_status"
	TypeUserType         = "user_type"
	TypeUserSex          = "system_user_sex"
	TypeDataScope        = "system_data_scope"
	TypeLoginType        = "system_login_type"
	TypeLoginResult      = "system_login_result"
	TypeSmsChannelCode   = "system_sms_channel_code"
	TypeSmsTemplateType  = "system_sms_template_type"
	TypeSmsSendStatus    = "system_sms_send_status"
	TypeSmsReceiveStatus = "system_sms_receive_status"
)

// ExcelDicts DictDataApiImpl#getDictDataList 给 Excel 字典列（DictFrameworkUtils）用：该类型全部状态的数据，按 sort 排序。
type ExcelDicts struct {
	service *Service
}

// NewExcelDicts 构造 Excel 字典列的数据来源。
func NewExcelDicts(service *Service) *ExcelDicts {
	return &ExcelDicts{service: service}
}

// GetDictDataList fwdict.DictAPI。
func (d *ExcelDicts) GetDictDataList(ctx context.Context, dictType string) ([]fwdict.DictData, error) {
	rows, err := d.service.GetDictDataListByDictType(ctx, dictType)
	if err != nil {
		return nil, err
	}
	list := make([]fwdict.DictData, len(rows))
	for i, row := range rows {
		list[i] = fwdict.DictData{Value: row.Value, Label: row.Label}
	}
	return list, nil
}

// exportType DictTypeController#export：字典类型.xls，工作表「数据」。
func (h *Handler) exportType(c *gin.Context) {
	req, err := bindTypePage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetDictTypePage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), NewExcelDicts(h.service))
	sheet := excel.NewSheet("数据", "字典主键", "字典名称", "字典类型", "状态")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, TypeCommonStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Name), excel.Text(row.Type), status)
	}
	excel.Write(c, "字典类型.xls", sheet)
}

// exportData DictDataController#export：字典数据.xls，工作表「数据」。
func (h *Handler) exportData(c *gin.Context) {
	req, err := bindDataPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetDictDataPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), NewExcelDicts(h.service))
	sheet := excel.NewSheet("数据", "字典编码", "字典排序", "字典标签", "字典键值", "字典类型", "状态")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, TypeCommonStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Int(row.Sort), excel.Text(row.Label), excel.Text(row.Value),
			excel.Text(row.DictType), status)
	}
	excel.Write(c, "字典数据.xls", sheet)
}
