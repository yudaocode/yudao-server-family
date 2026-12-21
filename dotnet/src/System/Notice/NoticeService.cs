using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Api;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Notice;

/// <summary>
/// 通知公告服务，对应 Java NoticeServiceImpl（推送对应 NoticeController#push）。
/// </summary>
public interface INoticeService
{
    /// <summary>NoticeServiceImpl#createNotice：请求里的字段照写（含 id）；status 为 null 取列默认 0，金仓允许空正文，创建时统一按非空约束返回系统异常。</summary>
    Task<long> CreateNoticeAsync(TenantScope tenant, long? operatorId, NoticeSaveReqVO request);

    /// <summary>NoticeServiceImpl#updateNotice：id 为 null 时不校验存在，updateById 也不改任何行；content、status 只写非 null 的值。</summary>
    Task UpdateNoticeAsync(TenantScope tenant, long? operatorId, NoticeSaveReqVO request);

    Task DeleteNoticeAsync(TenantScope tenant, long? operatorId, long id);

    /// <summary>NoticeServiceImpl#deleteNoticeList：直接 deleteByIds，不校验存在；null 成员匹配不到行。</summary>
    Task DeleteNoticeListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<NoticeRespVO?> GetNoticeAsync(TenantScope tenant, long id);

    Task<PageResult<NoticeRespVO>> GetNoticePageAsync(TenantScope tenant, NoticePageReqVO request);

    /// <summary>
    /// NoticeController#push：先查公告（不存在按系统异常，hutool Assert.notNull），再按 transport（区分大小写）经 WebSocket 或 SSE
    /// 发给请求租户全部在线的管理员；其它取值 400。SSE 关闭时 SSE 推送什么也不做。
    /// </summary>
    Task PushNoticeAsync(TenantScope tenant, long id, string transport);
}

/// <summary>
/// <see cref="INoticeService"/> 的实现。没有事务，与 Java 相同。
/// </summary>
internal sealed class NoticeService(
    DbFactory dbFactory,
    NoticeRepository repository,
    AppClock clock,
    IWebSocketSenderApi webSocketSenderApi,
    ISseSenderApi sseSenderApi) : INoticeService
{
    /// <summary>推送方式（NoticeController.TRANSPORT_WEBSOCKET、TRANSPORT_SSE）。</summary>
    public const string TransportWebSocket = "WEBSOCKET";

    private const string TransportSse = "SSE";

    private const string PushMessageType = "notice-push";

    public Task<long> CreateNoticeAsync(TenantScope tenant, long? operatorId, NoticeSaveReqVO request)
    {
        var row = new NoticeDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Title = request.Title!,
            Type = request.Type!.Value,
            Content = request.Content ?? throw new InvalidOperationException("system_notice.content 不能为 null"),
            Status = request.Status,
        };
        return dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id);
    }

    public async Task UpdateNoticeAsync(TenantScope tenant, long? operatorId, NoticeSaveReqVO request)
    {
        if (request.Id is not { } id)
        {
            return;
        }
        var db = dbFactory.Create();
        await ValidateNoticeExistsAsync(db, tenant, id).ConfigureAwait(false);
        await repository.UpdateByIdAsync(db, tenant, id, request, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteNoticeAsync(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateNoticeExistsAsync(db, tenant, id).ConfigureAwait(false);
        await repository.DeleteByIdsAsync(db, tenant, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public Task DeleteNoticeListAsync(TenantScope tenant, long? operatorId, LongList ids) =>
        repository.DeleteByIdsAsync(dbFactory.Create(), tenant, ids.Values, clock.Now(), operatorId);

    public async Task<NoticeRespVO?> GetNoticeAsync(TenantScope tenant, long id)
    {
        var row = await repository.SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : NoticeRespVO.Of(row);
    }

    public async Task<PageResult<NoticeRespVO>> GetNoticePageAsync(TenantScope tenant, NoticePageReqVO request)
    {
        var page = await repository.SelectPageAsync(dbFactory.Create(), tenant, request).ConfigureAwait(false);
        return page.Map(NoticeRespVO.Of);
    }

    public async Task PushNoticeAsync(TenantScope tenant, long id, string transport)
    {
        var row = await repository.SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false)
            ?? throw new InvalidOperationException("公告不能为空");
        var content = NoticePushContent.Of(row);
        switch (transport)
        {
            case TransportSse:
                await sseSenderApi.SendObjectAsync(tenant.IdOrNull, UserType.Admin, PushMessageType, content)
                    .ConfigureAwait(false);
                break;
            case TransportWebSocket:
                await webSocketSenderApi.SendObjectAsync(tenant.IdOrNull, UserType.Admin, PushMessageType, content)
                    .ConfigureAwait(false);
                break;
            default:
                throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "推送方式必须是 WEBSOCKET 或 SSE");
        }
    }

    private async Task ValidateNoticeExistsAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        if (await repository.SelectByIdAsync(db, tenant, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.NoticeNotFound);
        }
    }
}

/// <summary>
/// 通知公告查询，对应 Java NoticeMapper。
/// </summary>
internal sealed class NoticeRepository
{
    public async Task<NoticeDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        var rows = await db.TenantQueryable<NoticeDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>NoticeMapper#selectPage：likeIfPresent(title)、eqIfPresent(status)，按 id 倒序。</summary>
    public Task<PageResult<NoticeDO>> SelectPageAsync(ISqlSugarClient db, TenantScope tenant, NoticePageReqVO request) =>
        PageQueries.SelectPageAsync(
            () => db.TenantQueryable<NoticeDO>(tenant)
                .WhereIF(StringUtils.HasText(request.Title), it => it.Title.Contains(request.Title!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));

    /// <summary>updateById：title、type 必写（已校验非 null），content、status 只写非 null 的值。</summary>
    public Task<int> UpdateByIdAsync(ISqlSugarClient db, TenantScope tenant, long id, NoticeSaveReqVO request, DateTime now, long? operatorId)
    {
        var title = request.Title!;
        var type = request.Type!.Value;
        var update = db.TenantUpdateable<NoticeDO>(tenant)
            .SetColumns(it => it.Title == title)
            .SetColumns(it => it.Type == type);
        if (request.Content is { } content)
        {
            update = update.SetColumns(it => it.Content == content);
        }
        if (request.Status is { } status)
        {
            update = update.SetColumns(it => it.Status == status);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteByIdsAsync(ISqlSugarClient db, TenantScope tenant, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.TenantUpdateable<NoticeDO>(tenant).Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }
}
