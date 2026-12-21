using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Job;

/// <summary>管理后台 - 定时任务创建/修改 Request VO（JobSaveReqVO）。</summary>
public sealed class JobSaveReqVO
{
    public long? Id { get; set; }

    [NotEmpty("任务名称不能为空")]
    public string? Name { get; set; }

    [NotEmpty("处理器的名字不能为空")]
    public string? HandlerName { get; set; }

    public string? HandlerParam { get; set; }

    [NotEmpty("CRON 表达式不能为空")]
    public string? CronExpression { get; set; }

    [NotNull("重试次数不能为空")]
    public int? RetryCount { get; set; }

    [NotNull("重试间隔不能为空")]
    public int? RetryInterval { get; set; }

    public int? MonitorTimeout { get; set; }
}

/// <summary>管理后台 - 定时任务分页 Request VO（JobPageReqVO，接口参数带 @Valid）。</summary>
public sealed class JobPageReqVO : PageParam
{
    /// <summary>任务名称，模糊匹配。</summary>
    public string? Name { get; set; }

    /// <summary>任务状态，参见 JobStatusEnum。</summary>
    public int? Status { get; set; }

    /// <summary>处理器的名字，模糊匹配。</summary>
    public string? HandlerName { get; set; }
}

/// <summary>管理后台 - 定时任务 Response VO（JobRespVO）。</summary>
public sealed class JobRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public int Status { get; init; }

    public string HandlerName { get; init; } = "";

    public string? HandlerParam { get; init; }

    public string CronExpression { get; init; } = "";

    public int RetryCount { get; init; }

    public int RetryInterval { get; init; }

    public int MonitorTimeout { get; init; }

    public DateTime CreateTime { get; init; }

    internal static JobRespVO Of(JobDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Status = row.Status,
        HandlerName = row.HandlerName,
        HandlerParam = row.HandlerParam,
        CronExpression = row.CronExpression,
        RetryCount = row.RetryCount,
        RetryInterval = row.RetryInterval,
        MonitorTimeout = row.MonitorTimeout,
        CreateTime = row.CreateTime,
    };
}
