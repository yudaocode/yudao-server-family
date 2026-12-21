using Yudao.Framework.Excel;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Job;

/// <summary>定时任务导出（JobRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class JobExcel
{
    internal const string FileName = "定时任务.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<JobRespVO>> Columns =
    [
        ExcelColumn.LongText<JobRespVO>("任务编号", row => row.Id),
        ExcelColumn.Text<JobRespVO>("任务名称", row => row.Name),
        ExcelColumn.Dict<JobRespVO>("任务状态", DictTypeConstants.JobStatus, row => row.Status),
        ExcelColumn.Text<JobRespVO>("处理器的名字", row => row.HandlerName),
        ExcelColumn.Text<JobRespVO>("处理器的参数", row => row.HandlerParam),
        ExcelColumn.Text<JobRespVO>("CRON 表达式", row => row.CronExpression),
        ExcelColumn.Number<JobRespVO>("监控超时时间", row => row.MonitorTimeout),
        ExcelColumn.DateTime<JobRespVO>("创建时间", row => row.CreateTime),
    ];
}

/// <summary>任务日志导出（JobLogRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class JobLogExcel
{
    internal const string FileName = "任务日志.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<JobLogRespVO>> Columns =
    [
        ExcelColumn.LongText<JobLogRespVO>("日志编号", row => row.Id),
        ExcelColumn.LongText<JobLogRespVO>("任务编号", row => row.JobId),
        ExcelColumn.Text<JobLogRespVO>("处理器的名字", row => row.HandlerName),
        ExcelColumn.Text<JobLogRespVO>("处理器的参数", row => row.HandlerParam),
        ExcelColumn.Number<JobLogRespVO>("第几次执行", row => row.ExecuteIndex),
        ExcelColumn.DateTime<JobLogRespVO>("开始执行时间", row => row.BeginTime),
        ExcelColumn.DateTime<JobLogRespVO>("结束执行时间", row => row.EndTime),
        ExcelColumn.Number<JobLogRespVO>("执行时长", row => row.Duration),
        ExcelColumn.Dict<JobLogRespVO>("任务状态", DictTypeConstants.JobLogStatus, row => row.Status),
        ExcelColumn.Text<JobLogRespVO>("结果数据", row => row.Result),
        ExcelColumn.DateTime<JobLogRespVO>("创建时间", row => row.CreateTime),
    ];
}
