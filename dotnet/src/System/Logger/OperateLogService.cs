using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Logger;

/// <summary>
/// 操作日志，对应 Java OperateLogServiceImpl、OperateLogMapper。
/// </summary>
public interface IOperateLogService
{
    Task<OperateLogRespVO?> GetOperateLogAsync(TenantScope tenant, long id);

    /// <summary>分页，并按 @TransMethodResult 填 userName（easy-trans 翻译用户昵称）。</summary>
    Task<PageResult<OperateLogRespVO>> GetOperateLogPageAsync(TenantScope tenant, OperateLogPageReqVO request);
}

/// <summary>
/// <see cref="IOperateLogService"/> 与 <see cref="IOperateLogWriter"/> 的实现。trace_id 为空串（未接入链路追踪）；审计字段
/// creator、updater 为操作人（Java 的异步任务带着登录用户）；各列按列宽截断，避免超长的 User-Agent 让写入失败（Java 不截断，这条日志丢失）。
/// 分页的 userName 按租户查用户昵称、不套数据权限（Java 翻译时数据权限不生效）。
/// </summary>
internal sealed class OperateLogService(DbFactory dbFactory, AppClock clock) : IOperateLogService, IOperateLogWriter
{
    public async Task CreateOperateLogsAsync(long tenantId, OperateLogRequest request, IReadOnlyList<OperateLogRecord> records)
    {
        var db = dbFactory.Create();
        foreach (var record in records)
        {
            var row = new OperateLogDO
            {
                TraceId = "",
                UserId = request.UserId ?? 0,
                UserType = request.UserType,
                Type = StringUtils.Truncate(record.Type, 50),
                SubType = StringUtils.Truncate(record.SubType, 50),
                BizId = record.BizId,
                Action = StringUtils.Truncate(record.Action, 2000),
                Extra = StringUtils.Truncate(record.Extra, 2000),
                RequestMethod = StringUtils.Truncate(request.Method, 16),
                RequestUrl = StringUtils.Truncate(request.Url, 255),
                UserIp = StringUtils.Truncate(request.UserIp, 50),
                UserAgent = StringUtils.Truncate(request.UserAgent, 512),
                TenantId = tenantId,
            };
            await db.InsertAsync(row, clock.Now(), request.UserId).ConfigureAwait(false);
        }
    }

    public async Task<OperateLogRespVO?> GetOperateLogAsync(TenantScope tenant, long id)
    {
        var rows = await dbFactory.Create().TenantQueryable<OperateLogDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count == 0 ? null : OperateLogRespVO.Of(rows[0], null);
    }

    public async Task<PageResult<OperateLogRespVO>> GetOperateLogPageAsync(TenantScope tenant, OperateLogPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<OperateLogDO>(tenant)
                .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                .WhereIF(request.BizId is not null, it => it.BizId == request.BizId)
                .WhereIF(StringUtils.HasText(request.Type), it => it.Type.Contains(request.Type!))
                .WhereIF(StringUtils.HasText(request.SubType), it => it.SubType.Contains(request.SubType!))
                .WhereIF(StringUtils.HasText(request.Action), it => it.Action.Contains(request.Action!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        var userIds = page.List.Select(row => row.UserId).Distinct().ToList();
        var names = userIds.Count == 0
            ? new Dictionary<long, string>()
            : (await db.TenantQueryable<AdminUserDO>(tenant).Where(it => userIds.Contains(it.Id)).ToListAsync().ConfigureAwait(false))
                .ToDictionary(user => user.Id, user => user.Nickname);
        return page.Map(row => OperateLogRespVO.Of(row, names.GetValueOrDefault(row.UserId)));
    }
}
