package sms

import (
	"github.com/gin-gonic/gin"

	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
)

// exportTemplate SmsTemplateController#exportSmsTemplateExcel：短信模板.xls，工作表「数据」。
func (h *Handler) exportTemplate(c *gin.Context) {
	req, err := bindTemplatePage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetSmsTemplatePage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "编号", "短信签名", "开启状态", "模板编码", "模板名称", "模板内容", "备注",
		"短信 API 的模板编号", "短信渠道编号", "短信渠道编码", "创建时间")
	for _, row := range page.List {
		cells := make([]excel.Cell, 3)
		for i, d := range []struct {
			dictType string
			value    any
		}{{dict.TypeSmsTemplateType, row.Type}, {dict.TypeCommonStatus, row.Status}, {dict.TypeSmsChannelCode, row.ChannelCode}} {
			if cells[i], err = excel.DictCell(dicts, d.dictType, d.value); err != nil {
				web.Fail(c, err)
				return
			}
		}
		sheet.Add(excel.Long(row.ID), cells[0], cells[1], excel.Text(row.Code), excel.Text(row.Name),
			excel.Text(row.Content), excel.TextOf(row.Remark), excel.Text(row.APITemplateID), excel.Long(row.ChannelID),
			cells[2], excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "短信模板.xls", sheet)
}

// exportLog SmsLogController#exportSmsLogExcel：短信日志.xls，工作表「数据」。
// 短信参数列是 JsonConvert（JsonUtils#toJsonString）；验证码模板的验证码与分页一样遮蔽。
func (h *Handler) exportLog(c *gin.Context) {
	req, err := bindLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetSmsLogPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "编号", "短信渠道编号", "短信渠道编码", "模板编号", "模板编码", "短信类型", "短信内容",
		"短信参数", "短信 API 的模板编号", "手机号", "用户编号", "用户类型", "发送状态", "发送时间", "短信 API 发送结果的编码",
		"短信 API 发送失败的提示", "短信 API 发送返回的唯一请求 ID", "短信 API 发送返回的序号", "接收状态", "接收时间",
		"API 接收结果的编码", "API 接收结果的说明", "创建时间")
	for _, row := range page.List {
		cells := make([]excel.Cell, 4)
		for i, d := range []struct {
			dictType string
			value    any
		}{
			{dict.TypeSmsTemplateType, row.TemplateType}, {dict.TypeUserType, row.UserType},
			{dict.TypeSmsSendStatus, row.SendStatus}, {dict.TypeSmsReceiveStatus, row.ReceiveStatus},
		} {
			if cells[i], err = excel.DictCell(dicts, d.dictType, d.value); err != nil {
				web.Fail(c, err)
				return
			}
		}
		params := excel.Cell{}
		if !row.TemplateParams.IsNull() {
			params = excel.Text(row.TemplateParams.JSON())
		}
		sheet.Add(excel.Long(row.ID), excel.Long(row.ChannelID), excel.Text(row.ChannelCode), excel.Long(row.TemplateID),
			excel.Text(row.TemplateCode), cells[0], excel.Text(row.TemplateContent), params, excel.Text(row.APITemplateID),
			excel.Text(row.Mobile), excel.LongOf(row.UserID), cells[1], cells[2], excel.DateTimeOf(row.SendTime),
			excel.TextOf(row.APISendCode), excel.TextOf(row.APISendMsg), excel.TextOf(row.APIRequestID),
			excel.TextOf(row.APISerialNo), cells[3], excel.DateTimeOf(row.ReceiveTime), excel.TextOf(row.APIReceiveCode),
			excel.TextOf(row.APIReceiveMsg), excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "短信日志.xls", sheet)
}
