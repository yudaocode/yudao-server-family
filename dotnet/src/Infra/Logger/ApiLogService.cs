using SqlSugar;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Logger;

/// <summary>
/// API 访问日志的查询，对应 Java ApiAccessLogServiceImpl。两张表的实体继承 TenantBaseDO：读写都按租户。
/// </summary>
public interface IApiAccessLogService
{
    Task<ApiAccessLogRespVO?> GetApiAccessLogAsync(TenantScope tenant, long id);

    Task<PageResult<ApiAccessLogRespVO>> GetApiAccessLogPageAsync(TenantScope tenant, ApiAccessLogPageReqVO request);
}

/// <summary>
/// API 错误日志的查询与处理，对应 Java ApiErrorLogServiceImpl。
/// </summary>
public interface IApiErrorLogService
{
    Task<ApiErrorLogRespVO?> GetApiErrorLogAsync(TenantScope tenant, long id);

    Task<PageResult<ApiErrorLogRespVO>> GetApiErrorLogPageAsync(TenantScope tenant, ApiErrorLogPageReqVO request);

    /// <summary>
    /// ApiErrorLogServiceImpl#updateApiErrorLogProcess：只有未处理的日志能标记，处理状态的取值不校验；与 Java 一样先查再按编号
    /// 更新，不加锁。
    /// </summary>
    Task UpdateApiErrorLogProcessAsync(TenantScope tenant, long id, int processStatus, long? operatorId);
}

/// <summary>
/// 两种 API 日志的写入（<see cref="IApiLogWriter"/>，由框架的分发器在请求之外调用）与管理端查询。
/// </summary>
internal sealed class ApiLogService(DbFactory dbFactory, AppClock clock) : IApiLogWriter, IApiAccessLogService, IApiErrorLogService
{
    /// <summary>
    /// ApiAccessLogServiceImpl#createApiAccessLog：截断与列宽处理已在入队前完成（ApiLogBounds），这里原样写入。
    /// Spring Security 外层提交时登录用户已清空，creator、updater 仍以 SQL NULL 写入。
    /// </summary>
    public async Task CreateApiAccessLogAsync(ApiAccessLogRecord record, CancellationToken cancellationToken)
    {
        var row = new ApiAccessLogDO
        {
            TraceId = record.TraceId,
            UserId = record.UserId,
            UserType = record.UserType,
            ApplicationName = record.ApplicationName,
            RequestMethod = record.RequestMethod,
            RequestUrl = record.RequestUrl,
            RequestParams = record.RequestParams,
            UserIp = record.UserIp,
            UserAgent = record.UserAgent,
            OperateModule = record.OperateModule,
            OperateName = record.OperateName,
            OperateType = record.OperateType,
            BeginTime = record.BeginTime,
            EndTime = record.EndTime,
            Duration = record.Duration,
            ResultCode = record.ResultCode,
            ResultMsg = record.ResultMsg,
            TenantId = record.TenantId,
        };
        await dbFactory.Create().InsertWithNullAuditAsync(row, clock.Now(), null).ConfigureAwait(false);
    }

    /// <summary>ApiErrorLogServiceImpl#createApiErrorLog：处理状态为未处理，creator、updater 为发生异常时的登录用户。</summary>
    public async Task CreateApiErrorLogAsync(ApiErrorLogRecord record, CancellationToken cancellationToken)
    {
        var row = new ApiErrorLogDO
        {
            TraceId = record.TraceId,
            UserId = record.UserId,
            UserType = record.UserType,
            ApplicationName = record.ApplicationName,
            RequestMethod = record.RequestMethod,
            RequestUrl = record.RequestUrl,
            RequestParams = record.RequestParams,
            UserIp = record.UserIp,
            UserAgent = record.UserAgent,
            ExceptionTime = record.ExceptionTime,
            ExceptionName = record.ExceptionName,
            ExceptionMessage = record.ExceptionMessage,
            ExceptionRootCauseMessage = record.ExceptionRootCauseMessage,
            ExceptionStackTrace = record.ExceptionStackTrace,
            ExceptionClassName = record.ExceptionClassName,
            ExceptionFileName = record.ExceptionFileName,
            ExceptionMethodName = record.ExceptionMethodName,
            ExceptionLineNumber = record.ExceptionLineNumber,
            ProcessStatus = ApiErrorLogProcessStatus.Init,
            TenantId = record.TenantId,
        };
        await dbFactory.Create().InsertAsync(row, clock.Now(), record.Operator).ConfigureAwait(false);
    }

    public async Task<ApiAccessLogRespVO?> GetApiAccessLogAsync(TenantScope tenant, long id)
    {
        var rows = await dbFactory.Create().TenantQueryable<ApiAccessLogDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count == 0 ? null : ApiAccessLogRespVO.Of(rows[0]);
    }

    /// <summary>
    /// ApiAccessLogMapper#selectPage：eqIfPresent(user_id、user_type、application_name)、likeIfPresent(request_url)、
    /// betweenIfPresent(begin_time)、geIfPresent(duration)、eqIfPresent(result_code)，按 id 倒序。
    /// </summary>
    public async Task<PageResult<ApiAccessLogRespVO>> GetApiAccessLogPageAsync(TenantScope tenant, ApiAccessLogPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.BeginTime is { Length: > 0 } range ? range[0] : null;
        var end = request.BeginTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<ApiAccessLogDO>(tenant)
                .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                .WhereIF(!string.IsNullOrEmpty(request.ApplicationName), it => it.ApplicationName == request.ApplicationName)
                .WhereIF(StringUtils.HasText(request.RequestUrl), it => it.RequestUrl.Contains(request.RequestUrl!))
                .WhereIF(begin is not null, it => it.BeginTime >= begin)
                .WhereIF(end is not null, it => it.BeginTime <= end)
                .WhereIF(request.Duration is not null, it => it.Duration >= request.Duration)
                .WhereIF(request.ResultCode is not null, it => it.ResultCode == request.ResultCode),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(ApiAccessLogRespVO.Of);
    }

    public async Task<ApiErrorLogRespVO?> GetApiErrorLogAsync(TenantScope tenant, long id)
    {
        var row = await FindErrorLogAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : ApiErrorLogRespVO.Of(row);
    }

    /// <summary>
    /// ApiErrorLogMapper#selectPage：eqIfPresent(user_id、user_type、application_name)、likeIfPresent(request_url)、
    /// betweenIfPresent(exception_time)、eqIfPresent(process_status)，按 id 倒序。
    /// </summary>
    public async Task<PageResult<ApiErrorLogRespVO>> GetApiErrorLogPageAsync(TenantScope tenant, ApiErrorLogPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.ExceptionTime is { Length: > 0 } range ? range[0] : null;
        var end = request.ExceptionTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<ApiErrorLogDO>(tenant)
                .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                .WhereIF(!string.IsNullOrEmpty(request.ApplicationName), it => it.ApplicationName == request.ApplicationName)
                .WhereIF(StringUtils.HasText(request.RequestUrl), it => it.RequestUrl.Contains(request.RequestUrl!))
                .WhereIF(begin is not null, it => it.ExceptionTime >= begin)
                .WhereIF(end is not null, it => it.ExceptionTime <= end)
                .WhereIF(request.ProcessStatus is not null, it => it.ProcessStatus == request.ProcessStatus),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(ApiErrorLogRespVO.Of);
    }

    public async Task UpdateApiErrorLogProcessAsync(TenantScope tenant, long id, int processStatus, long? operatorId)
    {
        var db = dbFactory.Create();
        var row = await FindErrorLogAsync(db, tenant, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.ApiErrorLogNotFound);
        if (row.ProcessStatus != ApiErrorLogProcessStatus.Init)
        {
            throw ServiceException.Of(ErrorCodeConstants.ApiErrorLogProcessed);
        }
        var now = clock.Now();
        var update = db.TenantUpdateable<ApiErrorLogDO>(tenant)
            .SetColumns(it => it.ProcessStatus == processStatus)
            .SetColumns(it => it.ProcessTime == now);
        if (operatorId is { } processUserId)
        {
            update = update.SetColumns(it => it.ProcessUserId == processUserId);
        }
        // Java 先查后写；这里把「未处理」放进 UPDATE 条件，并发处理同一条时只有一个成功，另一个照 Java 的文案报已处理
        var init = ApiErrorLogProcessStatus.Init;
        if (await update.UpdateFill(now, operatorId).Where(it => it.Id == id && it.ProcessStatus == init).ExecuteCommandAsync().ConfigureAwait(false) == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.ApiErrorLogProcessed);
        }
    }

    private static async Task<ApiErrorLogDO?> FindErrorLogAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        var rows = await db.TenantQueryable<ApiErrorLogDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }
}
