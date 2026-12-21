using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Logger;

/// <summary>登录日志导出（LoginLogRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class LoginLogExcel
{
    internal const string FileName = "登录日志.xls";

    internal const string SheetName = "数据列表";

    internal static readonly IReadOnlyList<ExcelColumn<LoginLogRespVO>> Columns =
    [
        ExcelColumn.LongText<LoginLogRespVO>("日志主键", row => row.Id),
        ExcelColumn.Dict<LoginLogRespVO>("日志类型", DictTypeConstants.LoginType, row => row.LogType),
        ExcelColumn.Text<LoginLogRespVO>("用户账号", row => row.Username),
        ExcelColumn.Dict<LoginLogRespVO>("登录结果", DictTypeConstants.LoginResult, row => row.Result),
        ExcelColumn.Text<LoginLogRespVO>("登录 IP", row => row.UserIp),
        ExcelColumn.Text<LoginLogRespVO>("浏览器 UA", row => row.UserAgent),
        ExcelColumn.DateTime<LoginLogRespVO>("登录时间", row => row.CreateTime),
    ];
}

/// <summary>
/// 操作日志导出（OperateLogRespVO 的 <c>@ExcelProperty</c>）的列定义。用户类型在 Java 里有 <c>@DictFormat</c> 但没有指定 converter，
/// 不转标签，写数值。
/// </summary>
internal static class OperateLogExcel
{
    internal const string FileName = "操作日志.xls";

    internal const string SheetName = "数据列表";

    internal static readonly IReadOnlyList<ExcelColumn<OperateLogRespVO>> Columns =
    [
        ExcelColumn.LongText<OperateLogRespVO>("日志编号", row => row.Id),
        ExcelColumn.Text<OperateLogRespVO>("操作人", row => row.UserName),
        ExcelColumn.Number<OperateLogRespVO>("用户类型", row => row.UserType),
        ExcelColumn.Text<OperateLogRespVO>("操作模块类型", row => row.Type),
        ExcelColumn.Text<OperateLogRespVO>("操作名", row => row.SubType),
        ExcelColumn.LongText<OperateLogRespVO>("操作模块业务编号", row => row.BizId),
    ];
}
