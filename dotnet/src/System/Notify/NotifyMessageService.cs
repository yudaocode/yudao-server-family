using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Notify;

/// <summary>
/// 站内信，对应 Java NotifyMessageServiceImpl。system_notify_message 按租户隔离。「我的站内信」各接口的 userId、userType
/// 由 Controller 传入当前登录的管理员。
/// </summary>
public interface INotifyMessageService
{
    Task<NotifyMessageRespVO?> GetNotifyMessageAsync(TenantScope tenant, long id);

    Task<PageResult<NotifyMessageRespVO>> GetNotifyMessagePageAsync(TenantScope tenant, NotifyMessagePageReqVO request);

    Task<PageResult<NotifyMessageRespVO>> GetMyNotifyMessagePageAsync(TenantScope tenant, NotifyMessageMyPageReqVO request,
        long userId, int userType);

    /// <summary>
    /// NotifyMessageMapper#updateListRead(ids, userId, userType)：只改该用户未读的消息；null 成员匹配不到行。
    /// 空集合（<c>ids=</c>）在 Java 生成 <c>IN ()</c>，数据库报语法错误，这里按系统异常且不执行。
    /// </summary>
    Task UpdateNotifyMessageReadAsync(TenantScope tenant, long? operatorId, LongList ids, long userId, int userType);

    Task UpdateAllNotifyMessageReadAsync(TenantScope tenant, long? operatorId, long userId, int userType);

    /// <summary>
    /// NotifyMessageMapper#selectUnreadListByUserIdAndUserType（selectListLimitN）：size 为负数时按系统异常
    /// （IllegalArgumentException），为 0 时返回空列表。
    /// </summary>
    Task<List<NotifyMessageRespVO>> GetUnreadNotifyMessageListAsync(TenantScope tenant, long userId, int userType, int size);

    Task<long> GetUnreadNotifyMessageCountAsync(TenantScope tenant, long userId, int userType);
}

/// <summary>
/// <see cref="INotifyMessageService"/> 的实现。
/// </summary>
internal sealed class NotifyMessageService(DbFactory dbFactory, NotifyMessageRepository repository, AppClock clock) : INotifyMessageService
{
    public async Task<NotifyMessageRespVO?> GetNotifyMessageAsync(TenantScope tenant, long id)
    {
        var rows = await dbFactory.Create().TenantQueryable<NotifyMessageDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count == 0 ? null : NotifyMessageRespVO.Of(rows[0]);
    }

    public async Task<PageResult<NotifyMessageRespVO>> GetNotifyMessagePageAsync(TenantScope tenant, NotifyMessagePageReqVO request)
    {
        var page = await repository.SelectPageAsync(dbFactory.Create(), tenant, request).ConfigureAwait(false);
        return page.Map(NotifyMessageRespVO.Of);
    }

    public async Task<PageResult<NotifyMessageRespVO>> GetMyNotifyMessagePageAsync(TenantScope tenant, NotifyMessageMyPageReqVO request,
        long userId, int userType)
    {
        var page = await repository.SelectMyPageAsync(dbFactory.Create(), tenant, request, userId, userType).ConfigureAwait(false);
        return page.Map(NotifyMessageRespVO.Of);
    }

    public Task UpdateNotifyMessageReadAsync(TenantScope tenant, long? operatorId, LongList ids, long userId, int userType)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("标记已读的编号集合为空，生成的 IN () 语法错误");
        }
        return repository.UpdateListReadAsync(dbFactory.Create(), tenant, ids.Values, userId, userType, clock.Now(), operatorId);
    }

    public Task UpdateAllNotifyMessageReadAsync(TenantScope tenant, long? operatorId, long userId, int userType) =>
        repository.UpdateListReadAsync(dbFactory.Create(), tenant, null, userId, userType, clock.Now(), operatorId);

    public async Task<List<NotifyMessageRespVO>> GetUnreadNotifyMessageListAsync(TenantScope tenant, long userId, int userType, int size)
    {
        if (size < 0)
        {
            throw new InvalidOperationException("limit 不能为负数");
        }
        if (size == 0)
        {
            return [];
        }
        var rows = await dbFactory.Create().TenantQueryable<NotifyMessageDO>(tenant)
            .Where(it => it.UserId == userId && it.UserType == userType && it.ReadStatus == false)
            .OrderBy(it => it.Id, OrderByType.Desc).Take(size).ToListAsync().ConfigureAwait(false);
        return rows.Select(NotifyMessageRespVO.Of).ToList();
    }

    public async Task<long> GetUnreadNotifyMessageCountAsync(TenantScope tenant, long userId, int userType) =>
        await dbFactory.Create().TenantQueryable<NotifyMessageDO>(tenant)
            .Where(it => it.ReadStatus == false && it.UserId == userId && it.UserType == userType)
            .CountAsync().ConfigureAwait(false);
}

/// <summary>
/// 站内信查询，对应 Java NotifyMessageMapper。
/// </summary>
internal sealed class NotifyMessageRepository
{
    /// <summary>
    /// NotifyMessageMapper#selectPage(NotifyMessagePageReqVO)：eqIfPresent(userId、userType、templateType)、
    /// likeIfPresent(templateCode)、betweenIfPresent(createTime)，按 id 倒序。
    /// </summary>
    public Task<PageResult<NotifyMessageDO>> SelectPageAsync(ISqlSugarClient db, TenantScope tenant, NotifyMessagePageReqVO request)
    {
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        return PageQueries.SelectPageAsync(
            () => db.TenantQueryable<NotifyMessageDO>(tenant)
                .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                .WhereIF(StringUtils.HasText(request.TemplateCode), it => it.TemplateCode.Contains(request.TemplateCode!))
                .WhereIF(request.TemplateType is not null, it => it.TemplateType == request.TemplateType)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>
    /// NotifyMessageMapper#selectPage(NotifyMessageMyPageReqVO, userId, userType)：eqIfPresent(readStatus)、
    /// betweenIfPresent(createTime)，再按用户过滤，按 id 倒序。
    /// </summary>
    public Task<PageResult<NotifyMessageDO>> SelectMyPageAsync(ISqlSugarClient db, TenantScope tenant, NotifyMessageMyPageReqVO request,
        long userId, int userType)
    {
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var readStatus = request.ReadStatus;
        return PageQueries.SelectPageAsync(
            () => db.TenantQueryable<NotifyMessageDO>(tenant)
                .WhereIF(readStatus is not null, it => it.ReadStatus == readStatus)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end)
                .Where(it => it.UserId == userId && it.UserType == userType),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>
    /// NotifyMessageMapper#updateListRead：read_status 置 1、read_time 为当前时间（update(entity, wrapper) 同时填 updater、
    /// update_time），只改该用户未读的行；ids 为 null 时改该用户全部未读。
    /// </summary>
    public Task<int> UpdateListReadAsync(ISqlSugarClient db, TenantScope tenant, IReadOnlyList<long>? ids, long userId, int userType,
        DateTime now, long? operatorId)
    {
        var update = db.TenantUpdateable<NotifyMessageDO>(tenant)
            .SetColumns(it => it.ReadStatus == true)
            .SetColumns(it => it.ReadTime == now)
            .UpdateFill(now, operatorId)
            .Where(it => it.UserId == userId && it.UserType == userType && it.ReadStatus == false);
        if (ids is not null)
        {
            var list = ids.ToList();
            update = update.Where(it => list.Contains(it.Id));
        }
        return update.ExecuteCommandAsync();
    }
}
