<%if Cs.NeedsGlobalization%>
using System.Globalization;
<%end%>
<%if Cs.NeedsJson%>
using System.Text.Encodings.Web;
using System.Text.Json;
<%end%>
using Microsoft.Extensions.DependencyInjection;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
<%if Cs.HasLikeQuery%>
using Yudao.Framework.Common.Util;
<%end%>
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;

namespace <%Cs.Namespace%>;

/// <summary>
/// <%Cs.CommentXml%> Service，由代码生成器生成。
/// </summary>
public interface I<%Cs.Class%>Service
{
    Task<long> Create<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request);

    Task Update<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request);

    Task Delete<%Cs.Class%>Async(TenantScope tenant, long? operatorId, long id);

    /// <summary>批量删除：不校验是否存在，空集合什么都不做。</summary>
    Task Delete<%Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<<%Cs.Class%>RespVO?> Get<%Cs.Class%>Async(TenantScope tenant, long id);

    /// <summary>分页，按编号倒序。</summary>
    Task<PageResult<<%Cs.Class%>RespVO>> Get<%Cs.Class%>PageAsync(TenantScope tenant, <%Cs.Class%>PageReqVO request);
}

/// <summary>
/// <see cref="I<%Cs.Class%>Service"/> 的实现。
/// </summary>
internal sealed class <%Cs.Class%>Service(DbFactory dbFactory, AppClock clock) : I<%Cs.Class%>Service
{
<%if Cs.NeedsJson%>
    private static readonly JsonSerializerOptions JsonOptions = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

<%end%>
    /// <summary>创建：请求里的编号非 null 时照写。</summary>
    public async Task<long> Create<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
    {
        var row = new <%Cs.Class%>DO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
<%for c in Cs.SaveColumns%>
            <%c.Property%> = <%c.SaveValue%>,
<%end%>
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>更新：只写非 null 的字段。</summary>
    public async Task Update<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
    {
        var db = dbFactory.Create();
        var id = request.Id ?? throw ServiceException.Of(<%Cs.Class%>ErrorCodes.<%Cs.Class%>NotExists);
        await Validate<%Cs.Class%>ExistsAsync(db, tenant, id).ConfigureAwait(false);
        var update = db.TenantUpdateable<<%Cs.Class%>DO>(tenant);
<%for c in Cs.SaveColumns%>
<%c.UpdateStatement%>
<%end%>
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task Delete<%Cs.Class%>Async(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await Validate<%Cs.Class%>ExistsAsync(db, tenant, id).ConfigureAwait(false);
        await db.TenantUpdateable<<%Cs.Class%>DO>(tenant).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task Delete<%Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().TenantUpdateable<<%Cs.Class%>DO>(tenant).Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<<%Cs.Class%>RespVO?> Get<%Cs.Class%>Async(TenantScope tenant, long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : <%Cs.Class%>RespVO.Of(row);
    }

    public async Task<PageResult<<%Cs.Class%>RespVO>> Get<%Cs.Class%>PageAsync(TenantScope tenant, <%Cs.Class%>PageReqVO request)
    {
        var db = dbFactory.Create();
<%for c in Cs.RangeColumns%>
        var <%c.RangeVar%>Range = request.<%c.Property%> ?? [];
        var <%c.RangeVar%>Begin = <%c.RangeVar%>Range.Length > 0 ? <%c.RangeVar%>Range[0]<%c.RangeElement%> : null;
        var <%c.RangeVar%>End = <%c.RangeVar%>Range.Length > 1 ? <%c.RangeVar%>Range[1]<%c.RangeElement%> : null;
<%end%>
<%for c in Cs.DateValueColumns%>
        var <%c.QueryValueVar%> = request.<%c.Property%>?.ToDateTime(TimeOnly.MinValue);
<%end%>
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<<%Cs.Class%>DO>(tenant)<%for c in Cs.PageColumns%><%c.QueryWhere%><%end%>,
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(<%Cs.Class%>RespVO.Of);
    }

    private static async Task<<%Cs.Class%>DO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        var rows = await db.TenantQueryable<<%Cs.Class%>DO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task Validate<%Cs.Class%>ExistsAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        if (await SelectByIdAsync(db, tenant, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(<%Cs.Class%>ErrorCodes.<%Cs.Class%>NotExists);
        }
    }
<%if Cs.HasDecimalSave%>

    private static decimal? ParseDecimal(string? text) =>
        text is null ? null : decimal.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture);
<%end%>
<%if Cs.HasJsonQuery%>

    /// <summary>
    /// 集合字段（JSON 数组文本）包含某个元素，同 Java jsonArrayContains：整体等于 <c>[元素]</c>，或 LIKE 匹配首、中、尾。
    /// </summary>
    private static List<SugarParameter> JsonArrayContains(string name, object? value)
    {
        var element = value switch
        {
            string text => JsonSerializer.Serialize(text, JsonOptions),
            IFormattable number => number.ToString(null, CultureInfo.InvariantCulture),
            _ => "",
        };
        return
        [
            new(name + "_0", "[" + element + "]"),
            new(name + "_1", "[" + element + ",%"),
            new(name + "_2", "%," + element + ",%"),
            new(name + "_3", "%," + element + "]"),
        ];
    }
<%end%>
}

/// <summary>
/// 服务注册：在模块的注册扩展方法里调用 <c>services.Add<%Cs.Class%>()</c>，并在 RequiredColumns 里加上 <%Cs.TableNameXml%>。
/// 导出 Excel（/export-excel）在 Excel 阶段补充。
/// </summary>
public static class <%Cs.Class%>ServiceCollectionExtensions
{
    public static IServiceCollection Add<%Cs.Class%>(this IServiceCollection services)
    {
        services.AddSingleton<<%Cs.Class%>Service>();
        services.AddSingleton<I<%Cs.Class%>Service>(provider => provider.GetRequiredService<<%Cs.Class%>Service>());
        return services;
    }
}
