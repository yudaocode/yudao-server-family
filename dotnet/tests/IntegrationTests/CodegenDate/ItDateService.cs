using Microsoft.Extensions.DependencyInjection;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itdate;

/// <summary>
/// 日期查询演示 Service，由代码生成器生成。
/// </summary>
public interface IItDateService
{
    Task<long> CreateItDateAsync(TenantScope tenant, long? operatorId, ItDateSaveReqVO request);

    Task UpdateItDateAsync(TenantScope tenant, long? operatorId, ItDateSaveReqVO request);

    Task DeleteItDateAsync(TenantScope tenant, long? operatorId, long id);

    /// <summary>批量删除：不校验是否存在，空集合什么都不做。</summary>
    Task DeleteItDateListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<ItDateRespVO?> GetItDateAsync(TenantScope tenant, long id);

    /// <summary>分页，按编号倒序。</summary>
    Task<PageResult<ItDateRespVO>> GetItDatePageAsync(TenantScope tenant, ItDatePageReqVO request);
}

/// <summary>
/// <see cref="IItDateService"/> 的实现。
/// </summary>
internal sealed class ItDateService(DbFactory dbFactory, AppClock clock) : IItDateService
{
    /// <summary>创建：请求里的编号非 null 时照写。</summary>
    public async Task<long> CreateItDateAsync(TenantScope tenant, long? operatorId, ItDateSaveReqVO request)
    {
        var row = new ItDateDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Name = request.Name,
            Birthday = request.Birthday?.ToDateTime(TimeOnly.MinValue),
            VisitDate = request.VisitDate?.ToDateTime(TimeOnly.MinValue),
            VisitTime = request.VisitTime,
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>更新：只写非 null 的字段。</summary>
    public async Task UpdateItDateAsync(TenantScope tenant, long? operatorId, ItDateSaveReqVO request)
    {
        var db = dbFactory.Create();
        var id = request.Id ?? throw ServiceException.Of(ItDateErrorCodes.ItDateNotExists);
        await ValidateItDateExistsAsync(db, tenant, id).ConfigureAwait(false);
        var update = db.TenantUpdateable<ItDateDO>(tenant);
        if (request.Name is { } value0)
        {
            update = update.SetColumns(it => it.Name == value0);
        }
        if (request.Birthday is { } value1)
        {
            var date1 = value1.ToDateTime(TimeOnly.MinValue);
            update = update.SetColumns(it => it.Birthday == date1);
        }
        if (request.VisitDate is { } value2)
        {
            var date2 = value2.ToDateTime(TimeOnly.MinValue);
            update = update.SetColumns(it => it.VisitDate == date2);
        }
        if (request.VisitTime is { } value3)
        {
            update = update.SetColumns(it => it.VisitTime == value3);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task DeleteItDateAsync(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateItDateExistsAsync(db, tenant, id).ConfigureAwait(false);
        await db.TenantUpdateable<ItDateDO>(tenant).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteItDateListAsync(TenantScope tenant, long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().TenantUpdateable<ItDateDO>(tenant).Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<ItDateRespVO?> GetItDateAsync(TenantScope tenant, long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : ItDateRespVO.Of(row);
    }

    public async Task<PageResult<ItDateRespVO>> GetItDatePageAsync(TenantScope tenant, ItDatePageReqVO request)
    {
        var db = dbFactory.Create();
        var visitDateRange = request.VisitDate ?? [];
        var visitDateBegin = visitDateRange.Length > 0 ? visitDateRange[0]?.ToDateTime(TimeOnly.MinValue) : null;
        var visitDateEnd = visitDateRange.Length > 1 ? visitDateRange[1]?.ToDateTime(TimeOnly.MinValue) : null;
        var birthdayValue = request.Birthday?.ToDateTime(TimeOnly.MinValue);
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<ItDateDO>(tenant)
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name!.Contains(request.Name!))
                .WhereIF(birthdayValue is not null, it => it.Birthday == birthdayValue)
                .WhereIF(visitDateBegin is not null, it => it.VisitDate >= visitDateBegin)
                .WhereIF(visitDateEnd is not null, it => it.VisitDate <= visitDateEnd)
                .WhereIF(request.VisitTime is not null, it => it.VisitTime >= request.VisitTime),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(ItDateRespVO.Of);
    }

    private static async Task<ItDateDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        var rows = await db.TenantQueryable<ItDateDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task ValidateItDateExistsAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        if (await SelectByIdAsync(db, tenant, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ItDateErrorCodes.ItDateNotExists);
        }
    }
}

/// <summary>
/// 服务注册：在模块的注册扩展方法里调用 <c>services.AddItDate()</c>，并在 RequiredColumns 里加上 it_codegen_date。
/// 导出 Excel（/export-excel）在 Excel 阶段补充。
/// </summary>
public static class ItDateServiceCollectionExtensions
{
    public static IServiceCollection AddItDate(this IServiceCollection services)
    {
        services.AddSingleton<ItDateService>();
        services.AddSingleton<IItDateService>(provider => provider.GetRequiredService<ItDateService>());
        return services;
    }
}
