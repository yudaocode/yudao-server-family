using Yudao.Framework.Excel;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Logger;

/// <summary>API 访问日志导出（ApiAccessLogRespVO 的 <c>@ExcelProperty</c>）的列定义，没有创建时间。</summary>
internal static class ApiAccessLogExcel
{
    internal const string FileName = "API 访问日志.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<ApiAccessLogRespVO>> Columns =
    [
        ExcelColumn.LongText<ApiAccessLogRespVO>("日志主键", row => row.Id),
        ExcelColumn.Text<ApiAccessLogRespVO>("链路追踪编号", row => row.TraceId),
        ExcelColumn.LongText<ApiAccessLogRespVO>("用户编号", row => row.UserId),
        ExcelColumn.Dict<ApiAccessLogRespVO>("用户类型", DictTypeConstants.UserType, row => row.UserType),
        ExcelColumn.Text<ApiAccessLogRespVO>("应用名", row => row.ApplicationName),
        ExcelColumn.Text<ApiAccessLogRespVO>("请求方法名", row => row.RequestMethod),
        ExcelColumn.Text<ApiAccessLogRespVO>("请求地址", row => row.RequestUrl),
        ExcelColumn.Text<ApiAccessLogRespVO>("请求参数", row => row.RequestParams),
        ExcelColumn.Text<ApiAccessLogRespVO>("响应结果", row => row.ResponseBody),
        ExcelColumn.Text<ApiAccessLogRespVO>("用户 IP", row => row.UserIp),
        ExcelColumn.Text<ApiAccessLogRespVO>("浏览器 UA", row => row.UserAgent),
        ExcelColumn.Text<ApiAccessLogRespVO>("操作模块", row => row.OperateModule),
        ExcelColumn.Text<ApiAccessLogRespVO>("操作名", row => row.OperateName),
        ExcelColumn.Dict<ApiAccessLogRespVO>("操作分类", DictTypeConstants.OperateType, row => row.OperateType),
        ExcelColumn.DateTime<ApiAccessLogRespVO>("开始请求时间", row => row.BeginTime),
        ExcelColumn.DateTime<ApiAccessLogRespVO>("结束请求时间", row => row.EndTime),
        ExcelColumn.Number<ApiAccessLogRespVO>("执行时长", row => row.Duration),
        ExcelColumn.Number<ApiAccessLogRespVO>("结果码", row => row.ResultCode),
        ExcelColumn.Text<ApiAccessLogRespVO>("结果提示", row => row.ResultMsg),
    ];
}

/// <summary>
/// API 错误日志导出（ApiErrorLogRespVO 的 <c>@ExcelProperty</c>）的列定义。处理用户编号在 Java 是 Integer，写数值（.NET 的 long? 不能推断）。
/// </summary>
internal static class ApiErrorLogExcel
{
    internal const string FileName = "API 错误日志.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<ApiErrorLogRespVO>> Columns =
    [
        ExcelColumn.LongText<ApiErrorLogRespVO>("编号", row => row.Id),
        ExcelColumn.Text<ApiErrorLogRespVO>("链路追踪编号", row => row.TraceId),
        ExcelColumn.LongText<ApiErrorLogRespVO>("用户编号", row => row.UserId),
        ExcelColumn.Dict<ApiErrorLogRespVO>("用户类型", DictTypeConstants.UserType, row => row.UserType),
        ExcelColumn.Text<ApiErrorLogRespVO>("应用名", row => row.ApplicationName),
        ExcelColumn.Text<ApiErrorLogRespVO>("请求方法名", row => row.RequestMethod),
        ExcelColumn.Text<ApiErrorLogRespVO>("请求地址", row => row.RequestUrl),
        ExcelColumn.Text<ApiErrorLogRespVO>("请求参数", row => row.RequestParams),
        ExcelColumn.Text<ApiErrorLogRespVO>("用户 IP", row => row.UserIp),
        ExcelColumn.Text<ApiErrorLogRespVO>("浏览器 UA", row => row.UserAgent),
        ExcelColumn.DateTime<ApiErrorLogRespVO>("异常发生时间", row => row.ExceptionTime),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常名", row => row.ExceptionName),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常导致的消息", row => row.ExceptionMessage),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常导致的根消息", row => row.ExceptionRootCauseMessage),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常的栈轨迹", row => row.ExceptionStackTrace),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常发生的类全名", row => row.ExceptionClassName),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常发生的类文件", row => row.ExceptionFileName),
        ExcelColumn.Text<ApiErrorLogRespVO>("异常发生的方法名", row => row.ExceptionMethodName),
        ExcelColumn.Number<ApiErrorLogRespVO>("异常发生的方法所在行", row => row.ExceptionLineNumber),
        ExcelColumn.Dict<ApiErrorLogRespVO>("处理状态", DictTypeConstants.ApiErrorLogProcessStatus, row => row.ProcessStatus),
        ExcelColumn.DateTime<ApiErrorLogRespVO>("处理时间", row => row.ProcessTime),
        ExcelColumn.Number<ApiErrorLogRespVO>("处理用户编号", row => row.ProcessUserId),
        ExcelColumn.DateTime<ApiErrorLogRespVO>("创建时间", row => row.CreateTime),
    ];
}
