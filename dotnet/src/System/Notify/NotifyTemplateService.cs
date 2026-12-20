using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Notify;

/// <summary>
/// 站内信模板与发送，对应 Java NotifyTemplateServiceImpl、NotifySendServiceImpl。
/// system_notify_template 标注 @TenantIgnore，所有租户共用；发送写入的 system_notify_message 按请求租户隔离。
/// Java 按编码取模板时经 Redis 缓存（notify_template），模板修改、删除时清空整个缓存；这里每次查库，经接口的读写结果相同
/// （dotnet/AGENTS.md 第 13 节）。
/// </summary>
public interface INotifyTemplateService
{
    /// <summary>NotifyTemplateServiceImpl#createNotifyTemplate：请求里带 id 时照写，参数名从内容解析。</summary>
    Task<long> CreateNotifyTemplateAsync(long? operatorId, NotifyTemplateSaveReqVO request);

    /// <summary>NotifyTemplateServiceImpl#updateNotifyTemplate：id 为 null 时 selectById 查不到，报模板不存在；remark 为 null 时不写。</summary>
    Task UpdateNotifyTemplateAsync(long? operatorId, NotifyTemplateSaveReqVO request);

    Task DeleteNotifyTemplateAsync(long? operatorId, long id);

    /// <summary>NotifyTemplateServiceImpl#deleteNotifyTemplateList：直接 deleteByIds，不校验存在；null 成员匹配不到行。</summary>
    Task DeleteNotifyTemplateListAsync(long? operatorId, LongList ids);

    Task<NotifyTemplateRespVO?> GetNotifyTemplateAsync(long id);

    Task<PageResult<NotifyTemplateRespVO>> GetNotifyTemplatePageAsync(NotifyTemplatePageReqVO request);

    /// <summary>NotifyTemplateMapper#selectListByStatus：开启的模板，按主键顺序。</summary>
    Task<List<NotifyTemplateSimpleRespVO>> GetEnabledNotifyTemplateListAsync();

    /// <summary>
    /// NotifyTemplateController#sendNotify：userType 为 1 时按会员发送，其它都按管理员；模板关闭时不发送、返回 null。
    /// </summary>
    Task<long?> SendNotifyAsync(TenantScope tenant, long? operatorId, NotifyTemplateSendReqVO request);
}

/// <summary>
/// <see cref="INotifyTemplateService"/> 的实现。没有事务，与 Java 相同。
/// </summary>
internal sealed class NotifyTemplateService(DbFactory dbFactory, NotifyTemplateRepository repository, AppClock clock)
    : INotifyTemplateService
{
    /// <summary>UserTypeEnum.MEMBER。</summary>
    private const int UserTypeMember = 1;

    public async Task<long> CreateNotifyTemplateAsync(long? operatorId, NotifyTemplateSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateNotifyTemplateCodeDuplicateAsync(db, null, request.Code!).ConfigureAwait(false);
        var row = new NotifyTemplateDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Code = request.Code!,
            Type = request.Type!.Value,
            Nickname = request.Nickname!,
            Content = request.Content!,
            Params = NotifyTemplateParams.Encode(NotifyTemplateParams.Parse(request.Content!)),
            Status = request.Status!.Value,
            Remark = request.Remark,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateNotifyTemplateAsync(long? operatorId, NotifyTemplateSaveReqVO request)
    {
        if (request.Id is not { } id)
        {
            throw ServiceException.Of(ErrorCodeConstants.NotifyTemplateNotExists);
        }
        var db = dbFactory.Create();
        await ValidateNotifyTemplateExistsAsync(db, id).ConfigureAwait(false);
        await ValidateNotifyTemplateCodeDuplicateAsync(db, id, request.Code!).ConfigureAwait(false);
        await repository.UpdateByIdAsync(db, id, request, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteNotifyTemplateAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateNotifyTemplateExistsAsync(db, id).ConfigureAwait(false);
        await repository.DeleteByIdsAsync(db, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public Task DeleteNotifyTemplateListAsync(long? operatorId, LongList ids) =>
        repository.DeleteByIdsAsync(dbFactory.Create(), ids.Values, clock.Now(), operatorId);

    public async Task<NotifyTemplateRespVO?> GetNotifyTemplateAsync(long id)
    {
        var row = await repository.SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : NotifyTemplateRespVO.Of(row);
    }

    public async Task<PageResult<NotifyTemplateRespVO>> GetNotifyTemplatePageAsync(NotifyTemplatePageReqVO request)
    {
        var page = await repository.SelectPageAsync(dbFactory.Create(), request).ConfigureAwait(false);
        return page.Map(NotifyTemplateRespVO.Of);
    }

    public async Task<List<NotifyTemplateSimpleRespVO>> GetEnabledNotifyTemplateListAsync()
    {
        var rows = await repository.SelectListByStatusAsync(dbFactory.Create(), SystemEnums.StatusEnable).ConfigureAwait(false);
        return rows.Select(row => new NotifyTemplateSimpleRespVO { Id = row.Id, Name = row.Name, Code = row.Code }).ToList();
    }

    /// <summary>
    /// NotifySendServiceImpl#sendSingleNotify：模板关闭时返回 null；按模板内容里的参数名逐个校验值不为 null；内容按
    /// StrUtil.format 格式化。templateParams 为 null 而模板有参数时 Java 空指针，没有参数时写库违反 template_params 的
    /// NOT NULL，都按系统异常。
    /// </summary>
    public async Task<long?> SendNotifyAsync(TenantScope tenant, long? operatorId, NotifyTemplateSendReqVO request)
    {
        var userType = request.UserType == UserTypeMember ? UserTypeMember : SecurityConstants.UserTypeAdmin;
        var db = dbFactory.Create();
        var template = await repository.SelectByCodeAsync(db, request.TemplateCode!).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.NotifyTemplateNotExists);
        if (template.Status == SystemEnums.StatusDisable)
        {
            return null;
        }
        var templateParams = request.TemplateParams;
        ValidateTemplateParams(template, templateParams);
        var row = new NotifyMessageDO
        {
            TenantId = tenant.InsertId,
            UserId = request.UserId!.Value,
            UserType = userType,
            TemplateId = template.Id,
            TemplateCode = template.Code,
            TemplateType = template.Type,
            TemplateNickname = template.Nickname,
            TemplateContent = NotifyTemplateParams.Format(template.Content, templateParams),
            // null 时插入不写该列，由数据库报 template_params 没有默认值
            TemplateParams = templateParams?.ToJson(),
            ReadStatus = false,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>NotifySendServiceImpl#validateTemplateParams：Map#get 为 null 的参数名报「模板参数(名称)缺失」。</summary>
    private static void ValidateTemplateParams(NotifyTemplateDO template, JsonValue? templateParams)
    {
        var names = NotifyTemplateParams.Decode(template.Params)
            ?? throw new InvalidOperationException("站内信模板的 params 为 null");
        foreach (var name in names)
        {
            if (templateParams is null)
            {
                throw new InvalidOperationException("站内信模板有参数，templateParams 为 null");
            }
            // 历史数据里的 null 参数名：Map#get(null) 为 null
            if (name is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.NotifySendTemplateParamMiss, "null");
            }
            if (templateParams.Get(name).IsNull)
            {
                throw ServiceException.Of(ErrorCodeConstants.NotifySendTemplateParamMiss, name);
            }
        }
    }

    private async Task ValidateNotifyTemplateExistsAsync(ISqlSugarClient db, long id)
    {
        if (await repository.SelectByIdAsync(db, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.NotifyTemplateNotExists);
        }
    }

    /// <summary>管理侧查重取第一行（dotnet/AGENTS.md 第 13 节）。</summary>
    private async Task ValidateNotifyTemplateCodeDuplicateAsync(ISqlSugarClient db, long? id, string code)
    {
        var found = await repository.SelectFirstByCodeAsync(db, code).ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.NotifyTemplateCodeDuplicate, code);
        }
    }
}

/// <summary>
/// 站内信模板查询，对应 Java NotifyTemplateMapper（@TenantIgnore，不带租户条件）。
/// </summary>
internal sealed class NotifyTemplateRepository
{
    public async Task<NotifyTemplateDO?> SelectByIdAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<NotifyTemplateDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>管理侧查重：同编码取主键最小的一行。</summary>
    public async Task<NotifyTemplateDO?> SelectFirstByCodeAsync(ISqlSugarClient db, string code)
    {
        var rows = await db.QueryableNoTenant<NotifyTemplateDO>().Where(it => it.Code == code).OrderBy(it => it.Id).Take(1)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>NotifyTemplateMapper#selectByCode（selectOne）：多于一行时按系统异常（Java TooManyResultsException）。</summary>
    public async Task<NotifyTemplateDO?> SelectByCodeAsync(ISqlSugarClient db, string code)
    {
        var rows = await db.QueryableNoTenant<NotifyTemplateDO>().Where(it => it.Code == code).OrderBy(it => it.Id).Take(2)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException("有多个未删除的同编码站内信模板"),
        };
    }

    /// <summary>NotifyTemplateMapper#selectPage：likeIfPresent(code、name)、eqIfPresent(status)、betweenIfPresent(createTime)，按 id 倒序。</summary>
    public Task<PageResult<NotifyTemplateDO>> SelectPageAsync(ISqlSugarClient db, NotifyTemplatePageReqVO request)
    {
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        return PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<NotifyTemplateDO>()
                .WhereIF(StringUtils.HasText(request.Code), it => it.Code.Contains(request.Code!))
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    public Task<List<NotifyTemplateDO>> SelectListByStatusAsync(ISqlSugarClient db, int status) =>
        db.QueryableNoTenant<NotifyTemplateDO>().Where(it => it.Status == status).OrderBy(it => it.Id).ToListAsync();

    /// <summary>updateById：name、code、type、nickname、content、params、status 必写（已校验非 null），remark 只写非 null 的值。</summary>
    public Task<int> UpdateByIdAsync(ISqlSugarClient db, long id, NotifyTemplateSaveReqVO request, DateTime now, long? operatorId)
    {
        var name = request.Name!;
        var code = request.Code!;
        var type = request.Type!.Value;
        var nickname = request.Nickname!;
        var content = request.Content!;
        var parameters = NotifyTemplateParams.Encode(NotifyTemplateParams.Parse(content));
        var status = request.Status!.Value;
        var update = db.UpdateableNoTenant<NotifyTemplateDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Code == code)
            .SetColumns(it => it.Type == type)
            .SetColumns(it => it.Nickname == nickname)
            .SetColumns(it => it.Content == content)
            .SetColumns(it => it.Params == parameters)
            .SetColumns(it => it.Status == status);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteByIdsAsync(ISqlSugarClient db, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.UpdateableNoTenant<NotifyTemplateDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }
}
