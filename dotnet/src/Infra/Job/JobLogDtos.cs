using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Job;

public sealed class JobLogPageReqVO : PageParam
{
    /// <summary>任务编号。</summary>
    public long? JobId { get; set; }

    /// <summary>处理器的名字，模糊匹配。</summary>
    public string? HandlerName { get; set; }

    /// <summary>开始执行时间下限（geIfPresent）。Java 字段先写 @DateTimeFormat、再写 @Schema，绑定失败的文案按此顺序列出。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime? BeginTime { get; set; }

    /// <summary>结束执行时间上限（leIfPresent）。注解顺序同 <see cref="BeginTime"/>。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime? EndTime { get; set; }

    /// <summary>任务状态（Java JobLogStatusEnum：0 运行中、1 成功、2 失败）。</summary>
    public int? Status { get; set; }
}

public sealed class JobLogRespVO
{
    public long Id { get; init; }

    public long JobId { get; init; }

    public string HandlerName { get; init; } = "";

    public string? HandlerParam { get; init; }

    public int ExecuteIndex { get; init; }

    public DateTime BeginTime { get; init; }

    public DateTime? EndTime { get; init; }

    public int? Duration { get; init; }

    public int Status { get; init; }

    public string? Result { get; init; }

    public DateTime CreateTime { get; init; }

    internal static JobLogRespVO Of(JobLogDO row) => new()
    {
        Id = row.Id,
        JobId = row.JobId,
        HandlerName = row.HandlerName,
        HandlerParam = row.HandlerParam,
        ExecuteIndex = row.ExecuteIndex,
        BeginTime = row.BeginTime,
        EndTime = row.EndTime,
        Duration = row.Duration,
        Status = row.Status,
        Result = row.Result,
        CreateTime = row.CreateTime,
    };
}
