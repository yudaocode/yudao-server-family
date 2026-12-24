using System.Diagnostics;
using System.Linq.Expressions;
using Microsoft.Data.SqlClient;
using Microsoft.Extensions.Logging;
using MySqlConnector;
using Npgsql;
using SqlSugar;
using StackExchange.Redis;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Job;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Job;

/// <summary>
/// 定时任务服务，对应 Java JobServiceImpl；调度在 <see cref="JobScheduler"/>（本地模式，dotnet/AGENTS.md 第 9 节）。
/// </summary>
public interface IJobService
{
    Task<long> CreateJobAsync(long? operatorId, JobSaveReqVO request, CancellationToken cancellationToken);

    Task UpdateJobAsync(long? operatorId, JobSaveReqVO request, CancellationToken cancellationToken);

    Task UpdateJobStatusAsync(long? operatorId, long id, int status, CancellationToken cancellationToken);

    Task TriggerJobAsync(long id, CancellationToken cancellationToken);

    Task SyncJobAsync(CancellationToken cancellationToken);

    Task DeleteJobAsync(long? operatorId, long id, CancellationToken cancellationToken);

    /// <summary>JobServiceImpl#deleteJobList 先 selectByIds：空集合生成 <c>IN ()</c>，按系统异常。</summary>
    Task DeleteJobListAsync(long? operatorId, LongList ids, CancellationToken cancellationToken);

    Task<JobRespVO?> GetJobAsync(long id);

    /// <summary>JobMapper#selectPage：名称、处理器名模糊匹配，状态精确匹配，按编号倒序。</summary>
    Task<PageResult<JobRespVO>> GetJobPageAsync(JobPageReqVO request);

    /// <summary>
    /// JobController#getJobNextTimes：任务不存在返回空列表；表达式不能解析时按系统异常（CronUtils 抛 IllegalArgumentException），
    /// count 为负数同样（ArrayList 的容量不合法）；超过 <see cref="JobService.MaxNextTimes"/> 时按系统异常。
    /// </summary>
    Task<List<DateTime>> GetJobNextTimesAsync(long id, int count);
}

/// <summary>
/// <see cref="IJobService"/> 的实现。infra_job 是 Java <c>@TenantIgnore</c> 的表（没有 tenant_id 列），所有租户共用。
/// <para>
/// 调度以 infra_job 为准。本地模式只有一个调度实例：任务的改动与调度对齐在同一把进程内的锁里串行——创建、修改（处理器名查重 → 写库 → 替换调度）、
/// 改状态、删除、「执行一次」（确认存在 → 排队）、启动与「同步」（读库 → 对齐调度）。因此同一处理器名的并发创建只有一个成功，修改的查重用同一约束；
/// 删除之后不会再有新的排队，已排队未开始的随删除取消。这把锁不约束其它进程，集群模式的同名查重另取数据库锁（<see cref="InWriteTransactionAsync"/>）。
/// </para>
/// <para>
/// 等锁与取消：请求在取得锁之前取消（含与取得锁同时发生）时不再等锁、不做改动。写库不随请求取消（SqlSugar 的数据库调用不接受令牌），写库成功后按
/// 写入的值（锁内与库一致）替换调度、不再读库，客户端断开不会留下已提交而未同步到调度的状态。写库返回数据库自己的错误（如主键冲突）时语句没有写入，
/// 保持当前调度；其它错误（连接中断、超时，提交与否不确定）另限时 10 秒重读本次请求涉及的任务、按库对齐调度：修改、删除按编号，创建只认与本次写入的
/// 各列一致的行。重读也失败时只记日志，由「同步」对齐。
/// </para>
/// </summary>
internal sealed partial class JobService(DbFactory dbFactory, AppClock clock, JobScheduler scheduler, IConnectionMultiplexer redis,
    ILogger<JobService> logger) : IJobService, IDisposable
{
    /// <summary>get_next_times 的 count 上限。Java 按 count 预分配列表并逐个计算，没有上限；超过时按系统异常。</summary>
    internal const int MaxNextTimes = 10_000;

    /// <summary>写库出错后重读任务的时限。</summary>
    internal static readonly TimeSpan RefreshTimeout = TimeSpan.FromSeconds(10);

    /// <summary>集群模式下等待其它实例释放同名处理器锁的时限。</summary>
    private static readonly TimeSpan HandlerLockTimeout = TimeSpan.FromSeconds(5);

    internal static readonly DbLockRow HandlerLockRow = new("infra_job", "name", "status", "handler_name", "cron_expression");

    /// <summary>
    /// 最近一次修改没有传 handlerParam 的任务编号。库里保留原参数，而 Java 的 Cron 触发器（存在 qrtz_*）改为 null，两者不同，另存在 Redis，
    /// 重启后与其它实例都能读到；「同步」按库里的参数重建触发器，清空整个集合。
    /// </summary>
    private const string CronNullParamKey = "job:cron_null_param";

    private readonly SemaphoreSlim _mutex = new(1, 1);

    public void Dispose() => _mutex.Dispose();

    /// <summary>
    /// 取得 <see cref="_mutex"/> 后执行 <paramref name="work"/>。令牌已结束时返回其取消、不持有锁；取得锁与令牌结束同时就绪时等待方随机胜出，
    /// 所以取得之后再检查一次，同样按取消处理。
    /// </summary>
#pragma warning disable CA1068 // 令牌放在前面，使各调用处的 lambda 作为最后一个参数
    private async Task<T> WithLockAsync<T>(CancellationToken cancellationToken, Func<Task<T>> work)
    {
        await _mutex.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            cancellationToken.ThrowIfCancellationRequested();
            return await work().ConfigureAwait(false);
        }
        finally
        {
            _mutex.Release();
        }
    }

#pragma warning disable CA1859 // 重载按 lambda 是否带返回值选择，返回类型保持 Task
    private Task WithLockAsync(CancellationToken cancellationToken, Func<Task> work) =>
        WithLockAsync(cancellationToken, async () =>
        {
            await work().ConfigureAwait(false);
            return true;
        });
#pragma warning restore CA1859
#pragma warning restore CA1068

    /// <summary>
    /// 启动时加载开启的任务。处理器未登记的开启任务跳过并记警告：Java 启动只恢复 Quartz 存储（qrtz_*）里已有的任务，全新的库什么都不跑，
    /// 而根 SQL 的 infra_job 有四个开启的其它模块任务（如每 5 秒的 ai2IndexJob）。
    /// </summary>
    internal async Task StartAsync(CancellationToken cancellationToken)
    {
        var count = await ReconcileAllAsync(false, cancellationToken).ConfigureAwait(false);
        LogStarted(logger, count);
    }

    /// <summary>
    /// 按 infra_job 全量对齐调度：开启的重新调度，暂停的与库里已没有的停止调度。读库失败时不改动当前调度、返回错误。
    /// </summary>
    private Task<int> ReconcileAllAsync(bool scheduleUnknown, CancellationToken cancellationToken, bool polling = false) =>
        WithLockAsync(cancellationToken, async () =>
        {
            List<JobDO> rows;
            try
            {
                // 轮询占着任务管理的锁，读库随每轮时限取消
                rows = await dbFactory.Create().QueryableNoTenant<JobDO>().OrderBy(it => it.Id)
                    .ToListAsync(polling ? cancellationToken : CancellationToken.None).ConfigureAwait(false);
            }
            catch
            {
                LogReadFailed(logger);
                throw;
            }
            if (scheduleUnknown)
            {
                await redis.GetDatabase().KeyDeleteAsync(CronNullParamKey).ConfigureAwait(false);
                foreach (var row in rows)
                {
                    scheduler.Rebuild(DefinitionOf(row));
                }
            }
            else
            {
                await UseCronParamAsync(rows).ConfigureAwait(false);
            }
            var present = rows.Select(row => row.Id).ToHashSet();
            // 含只有排队中手动触发的任务：库里已删除（含直接写库）时取消这些排队
            foreach (var id in scheduler.KnownIds())
            {
                if (!present.Contains(id))
                {
                    LogNotInDatabase(logger, id);
                    scheduler.Remove(id);
                }
            }
            var count = 0;
            foreach (var row in rows)
            {
                if (polling && row.Status == JobStatus.Normal &&
                    (scheduler.Matches(DefinitionOf(row)) || !scheduler.HasHandler(row.HandlerName)))
                {
                    continue;
                }
                if (Apply(row.Id, row, scheduleUnknown))
                {
                    count++;
                }
            }
            return count;
        });

    /// <summary>按任务的当前状态替换调度：开启的调度，暂停的停止调度（排队中的手动触发保留）。调用方持有锁。</summary>
    private bool Apply(long id, JobDO? row, bool scheduleUnknown)
    {
        if (row is null || row.Status != JobStatus.Normal)
        {
            scheduler.Unschedule(id);
            return false;
        }
        if (!scheduler.HasHandler(row.HandlerName))
        {
            if (!scheduleUnknown)
            {
                LogUnknownHandlerSkipped(logger, id, row.HandlerName);
                scheduler.Unschedule(id);
                return false;
            }
            LogUnknownHandlerScheduled(logger, id, row.HandlerName);
        }
        return scheduler.Schedule(DefinitionOf(row));
    }

    /// <summary>
    /// 创建、修改提交之后按提交前算好的第一次触发调度：已过时立即触发一次。行不是开启状态、表达式与计算时不同或处理器未登记时同
    /// <see cref="Apply"/>。调用方持有锁。
    /// </summary>
    private bool ApplyPlanned(long id, JobDO? row, FirePlan plan)
    {
        if (row is null || row.Status != JobStatus.Normal || row.CronExpression != plan.Expression || !scheduler.HasHandler(row.HandlerName))
        {
            return Apply(id, row, true);
        }
        return scheduler.ScheduleFirst(DefinitionOf(row), plan.First);
    }

    internal Task RefreshAsync(CancellationToken token) => ReconcileAllAsync(false, token, polling: true);

    /// <summary>任务在库里的当前定义；已删除，或自动触发而任务已暂停时返回 null。</summary>
    internal async Task<JobDefinition?> LatestAsync(long id, bool manual)
    {
        var row = await FirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        if (row is null || (!manual && row.Status != JobStatus.Normal))
        {
            return null;
        }
        if (!manual)
        {
            await UseCronParamAsync([row]).ConfigureAwait(false);
        }
        return DefinitionOf(row);
    }

    /// <summary>把读出的行换成 Cron 触发器的参数（见 <see cref="CronNullParamKey"/>），只用于调度，不写回库。</summary>
    private async Task UseCronParamAsync(List<JobDO> rows)
    {
        var ids = (await redis.GetDatabase().SetMembersAsync(CronNullParamKey).ConfigureAwait(false)).Select(value => (long)value).ToHashSet();
        foreach (var row in rows.Where(row => ids.Contains(row.Id)))
        {
            row.HandlerParam = null;
        }
    }

    private static JobDefinition DefinitionOf(JobDO row) =>
        new(row.Id, row.HandlerName, row.HandlerParam, row.CronExpression, row.RetryCount, row.RetryInterval);

    /// <summary>
    /// JobServiceImpl#createJob（有事务）：校验 CRON、处理器名唯一（查重是 selectOne，已有多行按系统异常）、处理器已登记；插入后照 Java 加入 Quartz 的时机算第一次触发，
    /// 表达式不再触发（如过去的年份、等锁期间已过的一次性时间）或计算出错时按系统异常、事务回滚。请求里的 id 照写（BeanUtils 同名映射，MySQL）；
    /// Java 先以 INIT 插入、加入调度后改为 NORMAL，结果与直接写 NORMAL 相同。负数编号：Java 插入后回填生成键越界，事务随之回滚、不留行；这里在写库前
    /// 返回同样的系统异常、不写库（与没有事务、行保留的部门等创建不同）。提交后按算好的第一次触发调度。
    /// </summary>
    public Task<long> CreateJobAsync(long? operatorId, JobSaveReqVO request, CancellationToken cancellationToken)
    {
        ValidateCronExpression(request.CronExpression!);
        return WithLockAsync(cancellationToken, async () =>
        {
            var handlerName = request.HandlerName!;
            var row = new JobDO
            {
                // 显式编号先写进主键属性（InsertAsync 的约定），MySQL 照写；PostgreSQL 由序列覆盖
                Id = request.Id ?? 0,
                Name = request.Name!,
                Status = JobStatus.Normal,
                HandlerName = handlerName,
                HandlerParam = request.HandlerParam,
                CronExpression = request.CronExpression!,
                RetryCount = request.RetryCount!.Value,
                RetryInterval = request.RetryInterval!.Value,
                MonitorTimeout = request.MonitorTimeout ?? 0,
            };
            var write = new WriteProgress();
            long id;
            try
            {
                id = await InWriteTransactionAsync(handlerName, async tx =>
                {
                    var same = await tx.QueryableNoTenant<JobDO>().Where(it => it.HandlerName == handlerName).Take(2).ToListAsync().ConfigureAwait(false);
                    if (same.SingleOrDefault() is not null)
                    {
                        throw ServiceException.Of(ErrorCodeConstants.JobHandlerExists);
                    }
                    ValidateJobHandlerExists(handlerName);
                    // Java 先插入（负数编号在这里失败）、再加入 Quartz（不再触发在这里失败）；PostgreSQL 的主键取序列值，请求编号不生效
                    if (!tx.IsPostgreSql() && request.Id is < 0)
                    {
                        throw new InvalidOperationException("负数编号插入后回填生成键越界（Java createJob 的事务随之回滚，不留行）");
                    }
                    write.Started = true;
                    var inserted = await tx.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
                    write.Written = true;
                    write.Plan = ValidateWillFire(row.CronExpression);
                    return inserted;
                }).ConfigureAwait(false);
            }
            catch (Exception exception) when (write.MayBeCommitted)
            {
                await RefreshAfterWriteErrorAsync(exception, query => InsertedRows(query, row, request.Id), [], write.Plan).ConfigureAwait(false);
                throw;
            }
            row.Id = id;
            ApplyPlanned(id, row, write.Plan!.Value);
            return id;
        });
    }

    /// <summary>
    /// 创建写库出错、提交与否不确定时，库里能归属本次写入的行：自增编号未知，按写入的各列（值为 null、取列默认值的不比较）与创建时间
    /// （datetime 按秒取整，前后 1 秒）匹配，显式编号时再比较编号。锁内查重时没有同名处理器的未删除任务，同一进程不会另有匹配的行。
    /// </summary>
    private static ISugarQueryable<JobDO> InsertedRows(ISugarQueryable<JobDO> query, JobDO row, long? explicitId)
    {
        var handlerName = row.HandlerName;
        var name = row.Name;
        var status = row.Status;
        var cron = row.CronExpression;
        var retryCount = row.RetryCount;
        var retryInterval = row.RetryInterval;
        var monitorTimeout = row.MonitorTimeout;
        var from = row.CreateTime.AddSeconds(-1);
        var to = row.CreateTime.AddSeconds(1);
        var param = row.HandlerParam;
        var creator = row.Creator;
        var id = explicitId ?? 0;
        return query
            .Where(it => it.HandlerName == handlerName && it.Name == name && it.Status == status && it.CronExpression == cron)
            .Where(it => it.RetryCount == retryCount && it.RetryInterval == retryInterval && it.MonitorTimeout == monitorTimeout)
            .Where(it => it.CreateTime >= from && it.CreateTime <= to)
            .WhereIF(param is not null, it => it.HandlerParam == param)
            .WhereIF(creator is not null, it => it.Creator == creator)
            .WhereIF(id != 0, it => it.Id == id);
    }

    /// <summary>
    /// JobServiceImpl#updateJob：只有开启状态可以修改；handlerParam 为 null 时库里不改（updateById 跳过 null）、
    /// Cron 触发器的参数变为 null，monitorTimeout 为 null 时写 0。
    /// 处理器名改成其它未删除任务在用的名字时报 1_001_001_001（Java 不校验，Quartz 仍按旧名执行；这里按任务编号调度、执行新处理器，与 Go、Rust 相同）。
    /// </summary>
    public Task UpdateJobAsync(long? operatorId, JobSaveReqVO request, CancellationToken cancellationToken)
    {
        ValidateCronExpression(request.CronExpression!);
        return WithLockAsync(cancellationToken, async () =>
        {
            var handlerName = request.HandlerName!;
            var name = request.Name!;
            var cron = request.CronExpression!;
            var retryCount = request.RetryCount!.Value;
            var retryInterval = request.RetryInterval!.Value;
            var monitorTimeout = request.MonitorTimeout ?? 0;
            var id = request.Id ?? throw ServiceException.Of(ErrorCodeConstants.JobNotExists);
            var write = new WriteProgress();
            JobDO job;
            try
            {
                job = await InWriteTransactionAsync(handlerName, async tx =>
                {
                    // 持锁后再读：其它实例可能刚把本任务改成别的处理器名
                    var current = await ValidateJobExistsAsync(tx, id).ConfigureAwait(false);
                    if (current.Status != JobStatus.Normal)
                    {
                        throw ServiceException.Of(ErrorCodeConstants.JobUpdateOnlyNormalStatus);
                    }
                    ValidateJobHandlerExists(handlerName);
                    if (handlerName != current.HandlerName
                        && await FirstAsync(tx, it => it.HandlerName == handlerName && it.Id != id).ConfigureAwait(false) is not null)
                    {
                        throw ServiceException.Of(ErrorCodeConstants.JobHandlerExists);
                    }
                    write.Started = true;
                    var update = tx.UpdateableNoTenant<JobDO>()
                        .SetColumns(it => it.Name == name)
                        .SetColumns(it => it.HandlerName == handlerName)
                        .SetColumns(it => it.CronExpression == cron)
                        .SetColumns(it => it.RetryCount == retryCount)
                        .SetColumns(it => it.RetryInterval == retryInterval)
                        .SetColumns(it => it.MonitorTimeout == monitorTimeout);
                    if (request.HandlerParam is { } param)
                    {
                        update = update.SetColumns(it => it.HandlerParam == param);
                    }
                    await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
                    write.Written = true;
                    write.Plan = ValidateWillFire(cron);
                    var cache = redis.GetDatabase();
                    await (request.HandlerParam is null
                        ? cache.SetAddAsync(CronNullParamKey, id)
                        : cache.SetRemoveAsync(CronNullParamKey, id)).ConfigureAwait(false);
                    return current;
                }).ConfigureAwait(false);
            }
            catch (Exception exception) when (write.MayBeCommitted)
            {
                await RefreshAfterWriteErrorAsync(exception, query => query.Where(it => it.Id == id), [id], write.Plan).ConfigureAwait(false);
                throw;
            }
            var plan = write.Plan!.Value;
            job.Name = name;
            job.HandlerName = handlerName;
            job.CronExpression = cron;
            job.RetryCount = retryCount;
            job.RetryInterval = retryInterval;
            job.MonitorTimeout = monitorTimeout;
            job.HandlerParam = request.HandlerParam;
            ApplyPlanned(id, job, plan);
        });
    }

    /// <summary>JobServiceImpl#updateJobStatus：只能改为开启或暂停，且与当前状态不同。</summary>
    public Task UpdateJobStatusAsync(long? operatorId, long id, int status, CancellationToken cancellationToken)
    {
        if (status is not (JobStatus.Normal or JobStatus.Stop))
        {
            throw ServiceException.Of(ErrorCodeConstants.JobChangeStatusInvalid);
        }
        return WithLockAsync(cancellationToken, async () =>
        {
            var db = dbFactory.Create();
            var job = await ValidateJobExistsAsync(db, id).ConfigureAwait(false);
            if (job.Status == status)
            {
                throw ServiceException.Of(ErrorCodeConstants.JobChangeStatusEquals);
            }
            await UseCronParamAsync([job]).ConfigureAwait(false);
            try
            {
                await db.UpdateableNoTenant<JobDO>().SetColumns(it => it.Status == status).UpdateFill(clock.Now(), operatorId)
                    .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            }
            catch (Exception exception)
            {
                await RefreshAfterWriteErrorAsync(exception, query => query.Where(it => it.Id == id), [id], null).ConfigureAwait(false);
                throw;
            }
            job.Status = status;
            Apply(id, job, true);
        });
    }

    /// <summary>
    /// JobServiceImpl#triggerJob：校验存在后在后台执行一次，不等待结果、不重试，暂停的任务同样执行。
    /// 确认存在与排队在锁内，与删除互斥：删除之后不会再排队。
    /// </summary>
    public Task TriggerJobAsync(long id, CancellationToken cancellationToken) =>
        WithLockAsync(cancellationToken, async () =>
        {
            var job = await ValidateJobExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
            scheduler.Trigger(DefinitionOf(job));
        });

    /// <summary>
    /// JobServiceImpl#syncJob：按库重建调度。开启的任务（含处理器未登记的，到点写失败日志）重新调度，暂停的与库里已删除的停止调度。
    /// </summary>
    public async Task SyncJobAsync(CancellationToken cancellationToken)
    {
        var count = await ReconcileAllAsync(true, cancellationToken).ConfigureAwait(false);
        LogSynced(logger, count);
    }

    /// <summary>JobServiceImpl#deleteJob：逻辑删除（写 updater）后停止调度，并取消排队中、尚未开始的手动执行。</summary>
    public Task DeleteJobAsync(long? operatorId, long id, CancellationToken cancellationToken) =>
        WithLockAsync(cancellationToken, async () =>
        {
            _ = await ValidateJobExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
            await DeleteLockedAsync(operatorId, [id]).ConfigureAwait(false);
        });

    /// <summary>JobServiceImpl#deleteJobList：不校验存在（null 成员匹配不到行），删除后同单个删除。</summary>
    public Task DeleteJobListAsync(long? operatorId, LongList ids, CancellationToken cancellationToken)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("selectByIds 的编号为空，生成的 IN () 语法错误（Java 同样按系统异常）");
        }
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return Task.CompletedTask;
        }
        return WithLockAsync(cancellationToken, () => DeleteLockedAsync(operatorId, list));
    }

    private async Task DeleteLockedAsync(long? operatorId, List<long> ids)
    {
        try
        {
            await dbFactory.Create().UpdateableNoTenant<JobDO>().Where(it => ids.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
                .ConfigureAwait(false);
        }
        catch (Exception exception)
        {
            await RefreshAfterWriteErrorAsync(exception, query => query.Where(it => ids.Contains(it.Id)), ids, null).ConfigureAwait(false);
            throw;
        }
        foreach (var id in ids)
        {
            scheduler.Remove(id);
        }
    }

    public async Task<JobRespVO?> GetJobAsync(long id)
    {
        var row = await FirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : JobRespVO.Of(row);
    }

    public async Task<PageResult<JobRespVO>> GetJobPageAsync(JobPageReqVO request)
    {
        var db = dbFactory.Create();
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<JobDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(StringUtils.HasText(request.HandlerName), it => it.HandlerName.Contains(request.HandlerName!)),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(JobRespVO.Of);
    }

    public async Task<List<DateTime>> GetJobNextTimesAsync(long id, int count)
    {
        var job = await FirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        if (job is null)
        {
            return [];
        }
        return NextTimes(job.CronExpression, count);
    }

    /// <summary>CronUtils#getNextTimes：先解析表达式，再校验 count（负数、超过上限）；返回服务时区的墙上时间。</summary>
    internal List<DateTime> NextTimes(string expression, int count)
    {
        CronExpression cron;
        try
        {
            cron = new CronExpression(expression, scheduler.TimeZone);
        }
        catch (CronParseException)
        {
            throw new InvalidOperationException("CRON 表达式 " + expression + " 不正确");
        }
        if (count < 0)
        {
            throw new InvalidOperationException("Illegal Capacity: " + count);
        }
        if (count > MaxNextTimes)
        {
            throw new InvalidOperationException("count " + count + " 超过上限 " + MaxNextTimes);
        }
        var times = cron.GetNextTimes(DateTimeOffset.FromUnixTimeMilliseconds(clock.NowMillis()), count);
        return [.. times.Select(time => clock.FromEpochMilli(time.ToUnixTimeMilliseconds()))];
    }

    /// <summary>写库出错后对齐调度的重读：本次请求涉及的行（含已删除的行不在其中）。</summary>
    private async Task RefreshAfterWriteErrorAsync(Exception writeError, Func<ISugarQueryable<JobDO>, ISugarQueryable<JobDO>> where,
        IReadOnlyCollection<long> ids, FirePlan? plan)
    {
        if (JobWriteErrors.IsNotWritten(writeError))
        {
            return;
        }
        try
        {
            var rows = await where(dbFactory.Create().QueryableNoTenant<JobDO>()).OrderBy(it => it.Id).ToListAsync()
                .WaitAsync(RefreshTimeout).ConfigureAwait(false);
            await UseCronParamAsync(rows).ConfigureAwait(false);
            var present = new HashSet<long>();
            foreach (var row in rows)
            {
                present.Add(row.Id);
                if (plan is { } planned)
                {
                    ApplyPlanned(row.Id, row, planned);
                }
                else
                {
                    Apply(row.Id, row, true);
                }
            }
            foreach (var id in ids.Where(id => !present.Contains(id)))
            {
                scheduler.Remove(id);
            }
        }
#pragma warning disable CA1031 // 重读失败时保留当前调度并记日志，由「同步」对齐；原写库错误照常抛出
        catch (Exception)
#pragma warning restore CA1031
        {
            LogRefreshFailed(logger);
        }
    }

    private static async Task<JobDO?> FirstAsync(ISqlSugarClient db, Expression<Func<JobDO, bool>> where)
    {
        var rows = await db.QueryableNoTenant<JobDO>().Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>selectById(null) 返回 null，同样报不存在。</summary>
    private static async Task<JobDO> ValidateJobExistsAsync(ISqlSugarClient db, long? id)
    {
        if (id is not { } jobId)
        {
            throw ServiceException.Of(ErrorCodeConstants.JobNotExists);
        }
        return await FirstAsync(db, it => it.Id == jobId).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.JobNotExists);
    }

    /// <summary>
    /// Java 按 Bean 名查找 JobHandler；这里只在登记的处理器里找，Java 的「Bean 类型不正确」（1_001_001_007）不会出现。
    /// </summary>
    private void ValidateJobHandlerExists(string handlerName)
    {
        if (!scheduler.HasHandler(handlerName))
        {
            throw ServiceException.Of(ErrorCodeConstants.JobHandlerBeanNotExists);
        }
    }

    private static void ValidateCronExpression(string expression)
    {
        if (!CronExpression.IsValidExpression(expression))
        {
            throw ServiceException.Of(ErrorCodeConstants.JobCronExpressionValid);
        }
    }

    /// <summary>
    /// Quartz scheduleJob/rescheduleJob 先计算第一次触发：没有时抛 SchedulerException（「will never fire」），计算出错时抛运行时异常，
    /// 都按系统异常。同 Java 在事务里插入或更新之后、提交之前计算（写库等锁期间最后一次触发已过时按不再触发回滚，E2E
    /// <c>test_one_shot_rolls_back_when_last_time_passes_during_write</c>）；算出的第一次触发在提交后用于调度，提交期间已过时立即触发一次
    /// （Cron 触发器默认的 misfire 策略）。
    /// </summary>
    internal FirePlan ValidateWillFire(string expression)
    {
        var cron = new CronExpression(expression, scheduler.TimeZone);
        // Quartz computeFirstFireTime 从开始时间（去掉毫秒）减 1 秒之后找，本秒也算，已过就立即触发
        var first = cron.GetNextValidTimeAfter(DateTimeOffset.FromUnixTimeMilliseconds(clock.NowMillis()).AddSeconds(-1))
            ?? throw new InvalidOperationException("Based on configured schedule, the given trigger will never fire: " + expression);
        return new FirePlan(expression, first);
    }

    /// <summary>写库之后、提交之前算出的第一次触发，提交后按它调度。</summary>
    internal readonly record struct FirePlan(string Expression, DateTimeOffset First);

    /// <summary>
    /// 创建、修改事务的进度：还没开始写（校验失败、取锁失败）时库没有变化；语句已执行而没有算出第一次触发时，是 <see cref="ValidateWillFire"/>
    /// 抛出、事务已回滚。这两种都不必重读。
    /// </summary>
    private sealed class WriteProgress
    {
        public bool Started { get; set; }

        public bool Written { get; set; }

        public FirePlan? Plan { get; set; }

        public bool MayBeCommitted => Started && !(Written && Plan is null);
    }

    /// <summary>
    /// 创建、修改任务的事务。处理器名没有唯一约束，本地模式由进程内的锁串行；集群模式再按处理器名取数据库命名锁，从查重持有到提交
    /// （Java 由 Quartz 的 JobKey 挡住同名任务）。锁忙时短暂等待，超过 <see cref="HandlerLockTimeout"/> 按系统异常，未写库。
    /// </summary>
    private async Task<T> InWriteTransactionAsync<T>(string handlerName, Func<ISqlSugarClient, Task<T>> work)
    {
        if (!scheduler.ClusterEnabled)
        {
            return await dbFactory.InTransactionAsync(work).ConfigureAwait(false);
        }
        var started = Stopwatch.GetTimestamp();
        while (true)
        {
            try
            {
                return await DbNamedLock.InLockedTransactionAsync(dbFactory, "infra_job:" + handlerName, HandlerLockRow, work,
                    () => new HandlerLockBusyException()).ConfigureAwait(false);
            }
            catch (HandlerLockBusyException) when (Stopwatch.GetElapsedTime(started) < HandlerLockTimeout)
            {
                await Task.Delay(100).ConfigureAwait(false);
            }
        }
    }

    private sealed class HandlerLockBusyException() : TimeoutException("等待任务处理器名的数据库锁超时");

    [LoggerMessage(Level = LogLevel.Information, Message = "定时任务调度已启动 count={Count}")]
    private static partial void LogStarted(ILogger logger, int count);

    [LoggerMessage(Level = LogLevel.Information, Message = "[syncJob][同步完成] count={Count}")]
    private static partial void LogSynced(ILogger logger, int count);

    [LoggerMessage(Level = LogLevel.Error, Message = "读取定时任务失败，保留当前调度")]
    private static partial void LogReadFailed(ILogger logger);

    [LoggerMessage(Level = LogLevel.Information, Message = "定时任务已不在库中，停止调度 jobId={JobId}")]
    private static partial void LogNotInDatabase(ILogger logger, long jobId);

    [LoggerMessage(Level = LogLevel.Warning, Message = "定时任务的处理器未登记，启动时跳过；「同步」后按 Java 调度 jobId={JobId} handler={Handler}")]
    private static partial void LogUnknownHandlerSkipped(ILogger logger, long jobId, string handler);

    [LoggerMessage(Level = LogLevel.Warning, Message = "定时任务的处理器未登记，到点将写失败日志 jobId={JobId} handler={Handler}")]
    private static partial void LogUnknownHandlerScheduled(ILogger logger, long jobId, string handler);

    [LoggerMessage(Level = LogLevel.Error, Message = "写库出错后重读定时任务失败，调度可能与库不一致，请执行「同步」")]
    private static partial void LogRefreshFailed(ILogger logger);
}

/// <summary>写库错误的分类：数据库服务端明确拒绝的语句没有写入，其它错误（连接中断、超时）不能确定是否已提交。</summary>
internal static class JobWriteErrors
{
    /// <summary>
    /// 异常链里有 MySQL、PostgreSQL、SQL Server 服务端自己的错误（如主键冲突、锁等待超时）：单条语句在自动提交下已在服务端失败、没有写入。
    /// 客户端的命令超时、连不上服务器与连接中断、包着 IO 异常的错误不算。
    /// </summary>
    internal static bool IsNotWritten(Exception? exception)
    {
        for (var current = exception; current is not null; current = current.InnerException)
        {
            switch (current)
            {
                case PostgresException:
                    return true;
                case MySqlException { InnerException: null } mysql
                    when mysql.ErrorCode is not (MySqlErrorCode.CommandTimeoutExpired or MySqlErrorCode.UnableToConnectToHost):
                    return true;
                case SqlException sqlServer when IsSqlServerRejection(sqlServer.Number, sqlServer.Class):
                    return true;
                default:
                    break;
            }
        }
        return false;
    }

    /// <summary>SqlClient 的命令超时错误号为 -2；严重级别 20 起是连接级错误，语句结果不明。</summary>
    internal static bool IsSqlServerRejection(int number, byte severity) => number > 0 && severity is >= 11 and < 20;
}
