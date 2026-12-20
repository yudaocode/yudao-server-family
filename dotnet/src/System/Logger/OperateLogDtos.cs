using Yudao.Framework.Common.Pojo;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Logger;

/// <summary>管理后台 - 操作日志分页列表 Request VO（OperateLogPageReqVO，接口参数带 @Valid）。</summary>
public sealed class OperateLogPageReqVO : PageParam
{
    public long? UserId { get; set; }

    public long? BizId { get; set; }

    public string? Type { get; set; }

    public string? SubType { get; set; }

    public string? Action { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>管理后台 - 操作日志 Response VO（OperateLogRespVO）。</summary>
public sealed class OperateLogRespVO
{
    public long Id { get; init; }

    public string TraceId { get; init; } = "";

    public long UserId { get; init; }

    /// <summary>用户昵称：只有分页（@TransMethodResult）会填，详情为 null。</summary>
    public string? UserName { get; init; }

    public int UserType { get; init; }

    public string Type { get; init; } = "";

    public string SubType { get; init; } = "";

    public long BizId { get; init; }

    public string Action { get; init; } = "";

    public string Extra { get; init; } = "";

    public string? RequestMethod { get; init; }

    public string? RequestUrl { get; init; }

    public string? UserIp { get; init; }

    public string? UserAgent { get; init; }

    public DateTime CreateTime { get; init; }

    internal static OperateLogRespVO Of(OperateLogDO row, string? userName) => new()
    {
        Id = row.Id,
        TraceId = row.TraceId,
        UserId = row.UserId,
        UserName = userName,
        UserType = row.UserType,
        Type = row.Type,
        SubType = row.SubType,
        BizId = row.BizId,
        Action = row.Action,
        Extra = row.Extra,
        RequestMethod = row.RequestMethod,
        RequestUrl = row.RequestUrl,
        UserIp = row.UserIp,
        UserAgent = row.UserAgent,
        CreateTime = row.CreateTime,
    };
}
