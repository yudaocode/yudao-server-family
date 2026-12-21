using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Sms;

/// <summary>短信模板导出（SmsTemplateRespVO 的 <c>@ExcelProperty</c>）的列定义；类型列的表头 Java 原样是「短信签名」。</summary>
internal static class SmsTemplateExcel
{
    internal const string FileName = "短信模板.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<SmsTemplateRespVO>> Columns =
    [
        ExcelColumn.LongText<SmsTemplateRespVO>("编号", row => row.Id),
        ExcelColumn.Dict<SmsTemplateRespVO>("短信签名", DictTypeConstants.SmsTemplateType, row => row.Type),
        ExcelColumn.Dict<SmsTemplateRespVO>("开启状态", DictTypeConstants.CommonStatus, row => row.Status),
        ExcelColumn.Text<SmsTemplateRespVO>("模板编码", row => row.Code),
        ExcelColumn.Text<SmsTemplateRespVO>("模板名称", row => row.Name),
        ExcelColumn.Text<SmsTemplateRespVO>("模板内容", row => row.Content),
        ExcelColumn.Text<SmsTemplateRespVO>("备注", row => row.Remark),
        ExcelColumn.Text<SmsTemplateRespVO>("短信 API 的模板编号", row => row.ApiTemplateId),
        ExcelColumn.LongText<SmsTemplateRespVO>("短信渠道编号", row => row.ChannelId),
        ExcelColumn.DictText<SmsTemplateRespVO>("短信渠道编码", DictTypeConstants.SmsChannelCode, row => row.ChannelCode),
        ExcelColumn.DateTime<SmsTemplateRespVO>("创建时间", row => row.CreateTime),
    ];
}

/// <summary>短信日志导出（SmsLogRespVO 的 <c>@ExcelProperty</c>）的列定义；短信参数是 JsonConvert，渠道编码没有字典，原文输出。</summary>
internal static class SmsLogExcel
{
    internal const string FileName = "短信日志.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<SmsLogRespVO>> Columns =
    [
        ExcelColumn.LongText<SmsLogRespVO>("编号", row => row.Id),
        ExcelColumn.LongText<SmsLogRespVO>("短信渠道编号", row => row.ChannelId),
        ExcelColumn.Text<SmsLogRespVO>("短信渠道编码", row => row.ChannelCode),
        ExcelColumn.LongText<SmsLogRespVO>("模板编号", row => row.TemplateId),
        ExcelColumn.Text<SmsLogRespVO>("模板编码", row => row.TemplateCode),
        ExcelColumn.Dict<SmsLogRespVO>("短信类型", DictTypeConstants.SmsTemplateType, row => row.TemplateType),
        ExcelColumn.Text<SmsLogRespVO>("短信内容", row => row.TemplateContent),
        ExcelColumn.Json<SmsLogRespVO>("短信参数", row => row.TemplateParams),
        ExcelColumn.Text<SmsLogRespVO>("短信 API 的模板编号", row => row.ApiTemplateId),
        ExcelColumn.Text<SmsLogRespVO>("手机号", row => row.Mobile),
        ExcelColumn.LongText<SmsLogRespVO>("用户编号", row => row.UserId),
        ExcelColumn.Dict<SmsLogRespVO>("用户类型", DictTypeConstants.UserType, row => row.UserType),
        ExcelColumn.Dict<SmsLogRespVO>("发送状态", DictTypeConstants.SmsSendStatus, row => row.SendStatus),
        ExcelColumn.DateTime<SmsLogRespVO>("发送时间", row => row.SendTime),
        ExcelColumn.Text<SmsLogRespVO>("短信 API 发送结果的编码", row => row.ApiSendCode),
        ExcelColumn.Text<SmsLogRespVO>("短信 API 发送失败的提示", row => row.ApiSendMsg),
        ExcelColumn.Text<SmsLogRespVO>("短信 API 发送返回的唯一请求 ID", row => row.ApiRequestId),
        ExcelColumn.Text<SmsLogRespVO>("短信 API 发送返回的序号", row => row.ApiSerialNo),
        ExcelColumn.Dict<SmsLogRespVO>("接收状态", DictTypeConstants.SmsReceiveStatus, row => row.ReceiveStatus),
        ExcelColumn.DateTime<SmsLogRespVO>("接收时间", row => row.ReceiveTime),
        ExcelColumn.Text<SmsLogRespVO>("API 接收结果的编码", row => row.ApiReceiveCode),
        ExcelColumn.Text<SmsLogRespVO>("API 接收结果的说明", row => row.ApiReceiveMsg),
        ExcelColumn.DateTime<SmsLogRespVO>("创建时间", row => row.CreateTime),
    ];
}
