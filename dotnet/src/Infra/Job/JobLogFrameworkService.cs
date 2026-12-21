using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Job;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Job;

/// <summary>
/// 调度器的执行日志写入，对应 Java JobLogServiceImpl 的 createJobLog、updateJobLogResultAsync（<c>JobLogFrameworkService</c>）。
/// infra_job_log 是 <c>@TenantIgnore</c> 的表。调度线程没有登录用户：creator、updater 为 SQL NULL（BaseDO 的填充列无条件写入），
/// result 不写（列默认空串）。
/// </summary>
internal sealed class JobLogFrameworkService(DbFactory dbFactory, AppClock clock) : IJobLogSink
{
    public async Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam, int executeIndex,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var row = new JobLogDO
        {
            JobId = jobId,
            HandlerName = handlerName,
            HandlerParam = handlerParam,
            ExecuteIndex = executeIndex,
            BeginTime = clock.FromEpochMilli(beginTime.ToUnixTimeMilliseconds()),
            Status = JobLogStatus.Running,
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), null).ConfigureAwait(false);
    }

    /// <summary>
    /// 写结束时间、时长、状态与结果；result 为 null 时不写（updateById 跳过 null）。结果超出列宽时按数据库 strict 模式写库失败，
    /// 日志停在 RUNNING（与 Java 一样只记错误）。
    /// </summary>
    public async Task UpdateJobLogResultAsync(long logId, DateTimeOffset endTime, int duration, bool success, string? result,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var end = clock.FromEpochMilli(endTime.ToUnixTimeMilliseconds());
        var status = success ? JobLogStatus.Success : JobLogStatus.Failure;
        var update = dbFactory.Create().UpdateableNoTenant<JobLogDO>()
            .SetColumns(it => it.EndTime == end)
            .SetColumns(it => it.Duration == duration)
            .SetColumns(it => it.Status == status);
        if (result is not null)
        {
            update = update.SetColumns(it => it.Result == result);
        }
        // SqlSugar 的更新不接受令牌：上面已检查，写库期间不取消
        await update.UpdateFill(clock.Now(), null).Where(it => it.Id == logId).ExecuteCommandAsync(CancellationToken.None).ConfigureAwait(false);
    }
}
