using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Job;

/// <summary>
/// 定时任务日志的管理端查询，对应 Java JobLogServiceImpl 的 getJobLog、getJobLogPage。日志由调度执行时写入（JobLogFrameworkService），
/// 本服务的调度与执行器尚未实现（任务的 Cron 解析待定，dotnet/AGENTS.md 第 12 节），这里只读已有日志。
/// </summary>
public interface IJobLogService
{
    Task<JobLogRespVO?> GetJobLogAsync(long id);

    /// <summary>分页，按编号倒序。</summary>
    Task<PageResult<JobLogRespVO>> GetJobLogPageAsync(JobLogPageReqVO request);
}

/// <summary>
/// <see cref="IJobLogService"/> 的实现。infra_job_log 是 Java <c>@TenantIgnore</c> 的表（没有 tenant_id 列），不按租户过滤。
/// </summary>
internal sealed class JobLogService(DbFactory dbFactory) : IJobLogService
{
    public async Task<JobLogRespVO?> GetJobLogAsync(long id)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<JobLogDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : JobLogRespVO.Of(rows[0]);
    }

    /// <summary>
    /// JobLogMapper#selectPage：eqIfPresent(job_id)、likeIfPresent(handler_name)、geIfPresent(begin_time)、leIfPresent(end_time)、
    /// eqIfPresent(status)，按 id 倒序。
    /// </summary>
    public async Task<PageResult<JobLogRespVO>> GetJobLogPageAsync(JobLogPageReqVO request)
    {
        var db = dbFactory.Create();
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<JobLogDO>()
                .WhereIF(request.JobId is not null, it => it.JobId == request.JobId)
                .WhereIF(StringUtils.HasText(request.HandlerName), it => it.HandlerName.Contains(request.HandlerName!))
                .WhereIF(request.BeginTime is not null, it => it.BeginTime >= request.BeginTime)
                .WhereIF(request.EndTime is not null, it => it.EndTime <= request.EndTime)
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(JobLogRespVO.Of);
    }
}
