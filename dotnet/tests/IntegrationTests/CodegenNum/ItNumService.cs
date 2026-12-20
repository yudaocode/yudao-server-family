using System.Globalization;
using Microsoft.Extensions.DependencyInjection;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itnum;

/// <summary>
/// 数值查询演示 Service，由代码生成器生成。
/// </summary>
public interface IItNumService
{
    Task<long> CreateItNumAsync(TenantScope tenant, long? operatorId, ItNumSaveReqVO request);

    Task UpdateItNumAsync(TenantScope tenant, long? operatorId, ItNumSaveReqVO request);

    Task DeleteItNumAsync(TenantScope tenant, long? operatorId, long id);

    /// <summary>批量删除：不校验是否存在，空集合什么都不做。</summary>
    Task DeleteItNumListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<ItNumRespVO?> GetItNumAsync(TenantScope tenant, long id);

    /// <summary>分页，按编号倒序。</summary>
    Task<PageResult<ItNumRespVO>> GetItNumPageAsync(TenantScope tenant, ItNumPageReqVO request);
}

/// <summary>
/// <see cref="IItNumService"/> 的实现。
/// </summary>
internal sealed class ItNumService(DbFactory dbFactory, AppClock clock) : IItNumService
{
    /// <summary>创建：请求里的编号非 null 时照写。</summary>
    public async Task<long> CreateItNumAsync(TenantScope tenant, long? operatorId, ItNumSaveReqVO request)
    {
        var row = new ItNumDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Name = request.Name,
            Qty = request.Qty,
            Stock = request.Stock,
            Serial = request.Serial,
            Level = request.Level,
            Amount = ParseDecimal(request.Amount),
            Price = ParseDecimal(request.Price),
            Cost = ParseDecimal(request.Cost),
            Discount = ParseDecimal(request.Discount),
            Fee = ParseDecimal(request.Fee),
            Score = ParseDecimal(request.Score),
            Weight = ParseDecimal(request.Weight),
            Ratio = ParseDecimal(request.Ratio),
            Rate = ParseDecimal(request.Rate),
            Birthday = request.Birthday?.ToDateTime(TimeOnly.MinValue),
            VisitTime = request.VisitTime,
            ScoreRange = ParseDecimal(request.ScoreRange),
            RateRange = ParseDecimal(request.RateRange),
            X1 = request.X1,
            Price2 = ParseDecimal(request.Price2),
            X12 = request.X12,
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>更新：只写非 null 的字段。</summary>
    public async Task UpdateItNumAsync(TenantScope tenant, long? operatorId, ItNumSaveReqVO request)
    {
        var db = dbFactory.Create();
        var id = request.Id ?? throw ServiceException.Of(ItNumErrorCodes.ItNumNotExists);
        await ValidateItNumExistsAsync(db, tenant, id).ConfigureAwait(false);
        var update = db.TenantUpdateable<ItNumDO>(tenant);
        if (request.Name is { } value0)
        {
            update = update.SetColumns(it => it.Name == value0);
        }
        if (request.Qty is { } value1)
        {
            update = update.SetColumns(it => it.Qty == value1);
        }
        if (request.Stock is { } value2)
        {
            update = update.SetColumns(it => it.Stock == value2);
        }
        if (request.Serial is { } value3)
        {
            update = update.SetColumns(it => it.Serial == value3);
        }
        if (request.Level is { } value4)
        {
            update = update.SetColumns(it => it.Level == value4);
        }
        if (request.Amount is { } value5)
        {
            var parsed5 = decimal.Parse(value5, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Amount == parsed5);
        }
        if (request.Price is { } value6)
        {
            var parsed6 = decimal.Parse(value6, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Price == parsed6);
        }
        if (request.Cost is { } value7)
        {
            var parsed7 = decimal.Parse(value7, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Cost == parsed7);
        }
        if (request.Discount is { } value8)
        {
            var parsed8 = decimal.Parse(value8, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Discount == parsed8);
        }
        if (request.Fee is { } value9)
        {
            var parsed9 = decimal.Parse(value9, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Fee == parsed9);
        }
        if (request.Score is { } value10)
        {
            var parsed10 = decimal.Parse(value10, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Score == parsed10);
        }
        if (request.Weight is { } value11)
        {
            var parsed11 = decimal.Parse(value11, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Weight == parsed11);
        }
        if (request.Ratio is { } value12)
        {
            var parsed12 = decimal.Parse(value12, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Ratio == parsed12);
        }
        if (request.Rate is { } value13)
        {
            var parsed13 = decimal.Parse(value13, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Rate == parsed13);
        }
        if (request.Birthday is { } value14)
        {
            var date14 = value14.ToDateTime(TimeOnly.MinValue);
            update = update.SetColumns(it => it.Birthday == date14);
        }
        if (request.VisitTime is { } value15)
        {
            update = update.SetColumns(it => it.VisitTime == value15);
        }
        if (request.ScoreRange is { } value16)
        {
            var parsed16 = decimal.Parse(value16, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.ScoreRange == parsed16);
        }
        if (request.RateRange is { } value17)
        {
            var parsed17 = decimal.Parse(value17, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.RateRange == parsed17);
        }
        if (request.X1 is { } value18)
        {
            update = update.SetColumns(it => it.X1 == value18);
        }
        if (request.Price2 is { } value19)
        {
            var parsed19 = decimal.Parse(value19, NumberStyles.Float, CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Price2 == parsed19);
        }
        if (request.X12 is { } value20)
        {
            update = update.SetColumns(it => it.X12 == value20);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task DeleteItNumAsync(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateItNumExistsAsync(db, tenant, id).ConfigureAwait(false);
        await db.TenantUpdateable<ItNumDO>(tenant).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteItNumListAsync(TenantScope tenant, long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().TenantUpdateable<ItNumDO>(tenant).Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<ItNumRespVO?> GetItNumAsync(TenantScope tenant, long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : ItNumRespVO.Of(row);
    }

    public async Task<PageResult<ItNumRespVO>> GetItNumPageAsync(TenantScope tenant, ItNumPageReqVO request)
    {
        var db = dbFactory.Create();
        var serialRange = request.Serial ?? [];
        var serialBegin = serialRange.Length > 0 ? serialRange[0] : null;
        var serialEnd = serialRange.Length > 1 ? serialRange[1] : null;
        var levelRange = request.Level ?? [];
        var levelBegin = levelRange.Length > 0 ? levelRange[0] : null;
        var levelEnd = levelRange.Length > 1 ? levelRange[1] : null;
        var discountRange = request.Discount ?? [];
        var discountBegin = discountRange.Length > 0 ? discountRange[0] : null;
        var discountEnd = discountRange.Length > 1 ? discountRange[1] : null;
        var scoreRangeRange = request.ScoreRange ?? [];
        var scoreRangeBegin = scoreRangeRange.Length > 0 ? scoreRangeRange[0] : null;
        var scoreRangeEnd = scoreRangeRange.Length > 1 ? scoreRangeRange[1] : null;
        var rateRangeRange = request.RateRange ?? [];
        var rateRangeBegin = rateRangeRange.Length > 0 ? rateRangeRange[0] : null;
        var rateRangeEnd = rateRangeRange.Length > 1 ? rateRangeRange[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<ItNumDO>(tenant)
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name!.Contains(request.Name!))
                .WhereIF(request.Qty is not null, it => it.Qty > request.Qty)
                .WhereIF(StringUtils.HasText(request.Stock), db.QuoteName("stock") + " LIKE CONCAT('%', @p2, '%')", new { p2 = request.Stock })
                .WhereIF(serialBegin is not null, it => it.Serial >= serialBegin)
                .WhereIF(serialEnd is not null, it => it.Serial <= serialEnd)
                .WhereIF(levelBegin is not null, it => it.Level >= levelBegin)
                .WhereIF(levelEnd is not null, it => it.Level <= levelEnd)
                .WhereBigDecimal(db, "amount", "=", request.Amount, "p5")
                .WhereBigDecimal(db, "price", "<>", request.Price, "p6")
                .WhereBigDecimal(db, "cost", "<=", request.Cost, "p7")
                .WhereBigDecimal(db, "discount", ">=", discountBegin, "p8_0")
                .WhereBigDecimal(db, "discount", "<=", discountEnd, "p8_1")
                .WhereIF(StringUtils.HasText(request.Fee), db.QuoteName("fee") + " LIKE CONCAT('%', @p9, '%')", new { p9 = request.Fee })
                .WhereIF(request.Score is not null, db.QuoteName("score") + " >= @p10", new { p10 = request.Score })
                .WhereIF(request.Weight is not null, db.QuoteName("weight") + " = @p11", new { p11 = request.Weight })
                .WhereIF(request.Ratio is not null, db.QuoteName("ratio") + " < @p12", new { p12 = request.Ratio })
                .WhereIF(request.Rate is not null, db.QuoteName("rate") + " = @p13", new { p13 = request.Rate })
                .WhereIF(StringUtils.HasText(request.Birthday), db.QuoteName("birthday") + " LIKE CONCAT('%', @p14, '%')", new { p14 = request.Birthday })
                .WhereIF(StringUtils.HasText(request.VisitTime), db.QuoteName("visit_time") + " LIKE CONCAT('%', @p15, '%')", new { p15 = request.VisitTime })
                .WhereIF(scoreRangeBegin is not null, db.QuoteName("score_range") + " >= @p16_0", new { p16_0 = scoreRangeBegin })
                .WhereIF(scoreRangeEnd is not null, db.QuoteName("score_range") + " <= @p16_1", new { p16_1 = scoreRangeEnd })
                .WhereIF(rateRangeBegin is not null, db.QuoteName("rate_range") + " >= @p17_0", new { p17_0 = rateRangeBegin })
                .WhereIF(rateRangeEnd is not null, db.QuoteName("rate_range") + " <= @p17_1", new { p17_1 = rateRangeEnd })
                .WhereIF(request.X1 is not null, it => it.X1 == request.X1)
                .WhereBigDecimal(db, "c_price", "=", request.Price2, "p19")
                .WhereIF(request.X12 is not null, it => it.X12 == request.X12),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(ItNumRespVO.Of);
    }

    private static async Task<ItNumDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        var rows = await db.TenantQueryable<ItNumDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task ValidateItNumExistsAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        if (await SelectByIdAsync(db, tenant, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ItNumErrorCodes.ItNumNotExists);
        }
    }

    private static decimal? ParseDecimal(string? text) =>
        text is null ? null : decimal.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture);
}

/// <summary>
/// 服务注册：在模块的注册扩展方法里调用 <c>services.AddItNum()</c>，并在 RequiredColumns 里加上 it_codegen_num。
/// 导出 Excel（/export-excel）在 Excel 阶段补充。
/// </summary>
public static class ItNumServiceCollectionExtensions
{
    public static IServiceCollection AddItNum(this IServiceCollection services)
    {
        services.AddSingleton<ItNumService>();
        services.AddSingleton<IItNumService>(provider => provider.GetRequiredService<ItNumService>());
        return services;
    }
}
