namespace Yudao.Framework.Job;

/// <summary>
/// 任务处理器，对应 Java <c>JobHandler</c>。<see cref="Name"/> 是 Java 的 Bean 名（infra_job.handler_name）；
/// 返回的文本写进执行日志，返回 null 时不写（Java updateById 跳过 null，列保持默认的空串）。
/// </summary>
public interface IJobHandler
{
    /// <summary>处理器名（Bean 名，首字母小写）。</summary>
    string Name { get; }

    /// <param name="param">任务的处理器参数（infra_job.handler_param）。</param>
    /// <param name="cancellationToken">停止服务到期时取消；处理器应协作结束。</param>
    Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken);
}

/// <summary>
/// 执行日志的写入，对应 Java <c>JobLogFrameworkService</c>（由 Infra 实现）。令牌用于限时：调度器按每次写入 10 秒的时限取消它，
/// 数据库调用不支持取消的实现可以只在入口检查。
/// </summary>
public interface IJobLogSink
{
    /// <summary>写一条 RUNNING 日志，返回日志编号。</summary>
    Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam, int executeIndex,
        CancellationToken cancellationToken);

    /// <summary>写结束时间、时长（毫秒）、状态与结果；<paramref name="result"/> 为 null 时不写结果列。</summary>
    Task UpdateJobLogResultAsync(long logId, DateTimeOffset endTime, int duration, bool success, string? result,
        CancellationToken cancellationToken);
}

/// <summary>调度用到的任务定义（infra_job 的一行）。<see cref="RetryInterval"/> 的单位是毫秒。</summary>
public sealed record JobDefinition(long Id, string HandlerName, string? HandlerParam, string CronExpression, int RetryCount, int RetryInterval);
