using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Logger;

public sealed class ApiAccessLogPageReqVO : PageParam
{
    public long? UserId { get; set; }

    public int? UserType { get; set; }

    public string? ApplicationName { get; set; }

    public string? RequestUrl { get; set; }

    /// <summary>开始请求时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? BeginTime { get; set; }

    /// <summary>执行时长下限（毫秒，geIfPresent）。</summary>
    public int? Duration { get; set; }

    public int? ResultCode { get; set; }
}

public sealed class ApiAccessLogRespVO
{
    public long Id { get; init; }

    public string? TraceId { get; init; }

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string? ApplicationName { get; init; }

    public string? RequestMethod { get; init; }

    public string? RequestUrl { get; init; }

    public string? RequestParams { get; init; }

    public string? ResponseBody { get; init; }

    public string? UserIp { get; init; }

    public string? UserAgent { get; init; }

    public string? OperateModule { get; init; }

    public string? OperateName { get; init; }

    public int? OperateType { get; init; }

    public DateTime BeginTime { get; init; }

    public DateTime EndTime { get; init; }

    public int Duration { get; init; }

    public int ResultCode { get; init; }

    public string? ResultMsg { get; init; }

    public DateTime CreateTime { get; init; }

    internal static ApiAccessLogRespVO Of(ApiAccessLogDO row) => new()
    {
        Id = row.Id,
        TraceId = row.TraceId,
        UserId = row.UserId,
        UserType = row.UserType,
        ApplicationName = row.ApplicationName,
        RequestMethod = row.RequestMethod,
        RequestUrl = row.RequestUrl,
        RequestParams = row.RequestParams,
        ResponseBody = row.ResponseBody,
        UserIp = row.UserIp,
        UserAgent = row.UserAgent,
        OperateModule = row.OperateModule,
        OperateName = row.OperateName,
        OperateType = row.OperateType,
        BeginTime = row.BeginTime,
        EndTime = row.EndTime,
        Duration = row.Duration,
        ResultCode = row.ResultCode,
        ResultMsg = row.ResultMsg,
        CreateTime = row.CreateTime,
    };
}

public sealed class ApiErrorLogPageReqVO : PageParam
{
    public long? UserId { get; set; }

    public int? UserType { get; set; }

    public string? ApplicationName { get; set; }

    public string? RequestUrl { get; set; }

    /// <summary>异常发生时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? ExceptionTime { get; set; }

    public int? ProcessStatus { get; set; }
}

public sealed class ApiErrorLogRespVO
{
    public long Id { get; init; }

    public string? TraceId { get; init; }

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string? ApplicationName { get; init; }

    public string? RequestMethod { get; init; }

    public string? RequestUrl { get; init; }

    public string? RequestParams { get; init; }

    public string? UserIp { get; init; }

    public string? UserAgent { get; init; }

    public DateTime ExceptionTime { get; init; }

    public string? ExceptionName { get; init; }

    public string? ExceptionMessage { get; init; }

    public string? ExceptionRootCauseMessage { get; init; }

    public string? ExceptionStackTrace { get; init; }

    public string? ExceptionClassName { get; init; }

    public string? ExceptionFileName { get; init; }

    public string? ExceptionMethodName { get; init; }

    public int ExceptionLineNumber { get; init; }

    public int ProcessStatus { get; init; }

    public DateTime? ProcessTime { get; init; }

    public long? ProcessUserId { get; init; }

    public DateTime CreateTime { get; init; }

    internal static ApiErrorLogRespVO Of(ApiErrorLogDO row) => new()
    {
        Id = row.Id,
        TraceId = row.TraceId,
        UserId = row.UserId,
        UserType = row.UserType,
        ApplicationName = row.ApplicationName,
        RequestMethod = row.RequestMethod,
        RequestUrl = row.RequestUrl,
        RequestParams = row.RequestParams,
        UserIp = row.UserIp,
        UserAgent = row.UserAgent,
        ExceptionTime = row.ExceptionTime,
        ExceptionName = row.ExceptionName,
        ExceptionMessage = row.ExceptionMessage,
        ExceptionRootCauseMessage = row.ExceptionRootCauseMessage,
        ExceptionStackTrace = row.ExceptionStackTrace,
        ExceptionClassName = row.ExceptionClassName,
        ExceptionFileName = row.ExceptionFileName,
        ExceptionMethodName = row.ExceptionMethodName,
        ExceptionLineNumber = row.ExceptionLineNumber,
        ProcessStatus = row.ProcessStatus,
        ProcessTime = row.ProcessTime,
        ProcessUserId = row.ProcessUserId,
        CreateTime = row.CreateTime,
    };
}
