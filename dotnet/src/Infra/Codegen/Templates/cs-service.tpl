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
<%if !IsTree%>
using Yudao.Framework.Common.Pojo;
<%end%>
<%if Cs.HasLikeQuery%>
using Yudao.Framework.Common.Util;
<%end%>
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
<%if !IsTree%>
using Yudao.Framework.Web.Binding;
<%end%>

namespace <%Cs.Namespace%>;

/// <summary>
/// <%Cs.CommentXml%> Service，由代码生成器生成。
/// </summary>
public interface I<%Cs.Class%>Service
{
    Task<long> Create<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request);

    Task Update<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request);

    Task Delete<%Cs.Class%>Async(TenantScope tenant, long? operatorId, long id);

<%if !IsTree%>
    /// <summary>批量删除：不校验是否存在，空集合什么都不做。</summary>
    Task Delete<%Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, LongList ids);

<%end%>
    Task<<%Cs.Class%>RespVO?> Get<%Cs.Class%>Async(TenantScope tenant, long id);

<%if IsTree%>
    Task<IReadOnlyList<<%Cs.Class%>RespVO>> Get<%Cs.Class%>ListAsync(TenantScope tenant, <%Cs.Class%>ListReqVO request);
<%else%>
    /// <summary>分页，按编号倒序。</summary>
    Task<PageResult<<%Cs.Class%>RespVO>> Get<%Cs.Class%>PageAsync(TenantScope tenant, <%Cs.Class%>PageReqVO request);
<%end%>
<%for s in Cs.Subs%>

<%if Cs.HasErpSubs%>
    Task<PageResult<<%s.Cs.Class%>RespVO>> Get<%s.Cs.Class%>PageAsync(TenantScope tenant, PageParam page, <%s.JoinParamType%> parentId);

    Task<long> Create<%s.Cs.Class%>Async(TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request);

    Task Update<%s.Cs.Class%>Async(TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request);

    Task Delete<%s.Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, IReadOnlyList<long> ids);

    Task<<%s.Cs.Class%>RespVO?> Get<%s.Cs.Class%>Async(TenantScope tenant, long id);
<%else%>
    Task<<%s.LookupType%>> Get<%s.LookupName%>Async(TenantScope tenant, <%s.JoinParamType%> parentId);
<%end%>
<%end%>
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
<%if Cs.WritesSubs%>
    public Task<long> Create<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request) =>
        dbFactory.InTransactionAsync(db => Create<%Cs.Class%>Async(db, tenant, operatorId, request));

    private async Task<long> Create<%Cs.Class%>Async(ISqlSugarClient db, TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
<%else%>
    public async Task<long> Create<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
<%end%>
    {
<%if IsTree%>
        var db = dbFactory.Create();
        await ValidateTreeAsync(db, tenant, null, request).ConfigureAwait(false);
<%end%>
        var row = new <%Cs.Class%>DO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
<%for c in Cs.SaveColumns%>
            <%c.Property%> = <%c.SaveValue%>,
<%end%>
        };
<%if Cs.WritesSubs%>
        var id = await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
<%for s in Cs.Subs%>
<%if s.Many%>
        foreach (var child in request.<%s.Property%> ?? [])
        {
            await Insert<%s.Cs.Class%>Async(db, tenant, operatorId, child, id).ConfigureAwait(false);
        }
<%else%>
        if (request.<%s.Property%> is not null)
        {
            await Insert<%s.Cs.Class%>Async(db, tenant, operatorId, request.<%s.Property%>, id).ConfigureAwait(false);
        }
<%end%>
<%end%>
        return id;
<%else%>
<%if IsTree%>
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
<%else%>
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
<%end%>
<%end%>
    }

    /// <summary>更新：只写非 null 的字段。</summary>
<%if Cs.WritesSubs%>
    public Task Update<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request) =>
        dbFactory.InTransactionAsync(db => Update<%Cs.Class%>Async(db, tenant, operatorId, request));

    private async Task<bool> Update<%Cs.Class%>Async(ISqlSugarClient db, TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
    {
<%else%>
    public async Task Update<%Cs.Class%>Async(TenantScope tenant, long? operatorId, <%Cs.Class%>SaveReqVO request)
    {
        var db = dbFactory.Create();
<%end%>
        var id = request.Id ?? throw ServiceException.Of(<%Cs.Class%>ErrorCodes.<%Cs.Class%>NotExists);
        await Validate<%Cs.Class%>ExistsAsync(db, tenant, id).ConfigureAwait(false);
<%if IsTree%>
        await ValidateTreeAsync(db, tenant, id, request).ConfigureAwait(false);
<%end%>
        var update = db.TenantUpdateable<<%Cs.Class%>DO>(tenant);
<%for c in Cs.SaveColumns%>
<%c.UpdateStatement%>
<%end%>
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
<%if Cs.WritesSubs%>
<%for s in Cs.Subs%>
        await Save<%s.Cs.Class%>Async(db, tenant, operatorId, id, request.<%s.Property%>).ConfigureAwait(false);
<%end%>
        return true;
<%end%>
    }

<%if Cs.HasSubs%>
    public Task Delete<%Cs.Class%>Async(TenantScope tenant, long? operatorId, long id) =>
        dbFactory.InTransactionAsync(async db =>
        {
            await Validate<%Cs.Class%>ExistsAsync(db, tenant, id).ConfigureAwait(false);
            return await Delete<%Cs.Class%>ListAsync(db, tenant, operatorId, [id]).ConfigureAwait(false);
        });

    public Task Delete<%Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, LongList ids) =>
        ids.Values.Count == 0 ? Task.CompletedTask : dbFactory.InTransactionAsync(db => Delete<%Cs.Class%>ListAsync(db, tenant, operatorId, ids.Values.ToList()));

    private async Task<bool> Delete<%Cs.Class%>ListAsync(ISqlSugarClient db, TenantScope tenant, long? operatorId, List<long> ids)
    {
        await db.TenantUpdateable<<%Cs.Class%>DO>(tenant).Where(it => ids.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
<%for s in Cs.Subs%>
        var keys<%s.Cs.Class%> = ids.Select(<%s.Cs.Class%>Key).ToList();
        await db.TenantUpdateable<<%s.Cs.Class%>DO>(tenant).Where(it => keys<%s.Cs.Class%>.Contains(it.<%s.JoinProperty%>))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
<%end%>
        return true;
    }

<%else%>
    public async Task Delete<%Cs.Class%>Async(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await Validate<%Cs.Class%>ExistsAsync(db, tenant, id).ConfigureAwait(false);
<%if IsTree%>
        if (await db.TenantQueryable<<%Cs.Class%>DO>(tenant).Where(it => it.<%Cs.TreeParent%> == id).AnyAsync().ConfigureAwait(false))
        {
            throw ServiceException.Of(<%Cs.Class%>ErrorCodes.HasChildren);
        }
<%end%>
        await db.TenantUpdateable<<%Cs.Class%>DO>(tenant).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

<%if !IsTree%>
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

<%end%>
<%end%>
    public async Task<<%Cs.Class%>RespVO?> Get<%Cs.Class%>Async(TenantScope tenant, long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : <%Cs.Class%>RespVO.Of(row);
    }

<%if IsTree%>
    private static async Task ValidateTreeAsync(ISqlSugarClient db, TenantScope tenant, long? id, <%Cs.Class%>SaveReqVO request)
    {
        long? parentId = request.<%Cs.TreeParent%>;
        if (parentId is not null and not 0)
        {
            if (parentId == id)
            {
                throw ServiceException.Of(<%Cs.Class%>ErrorCodes.ParentError);
            }
            var parent = await SelectByIdAsync(db, tenant, parentId.Value).ConfigureAwait(false)
                ?? throw ServiceException.Of(<%Cs.Class%>ErrorCodes.ParentNotExists);
            for (var i = 0; id is not null && i < short.MaxValue; i++)
            {
                parentId = parent.<%Cs.TreeParent%>;
                if (parentId == id)
                {
                    throw ServiceException.Of(<%Cs.Class%>ErrorCodes.ParentIsChild);
                }
                if (parentId is null or 0)
                {
                    break;
                }
                parent = await SelectByIdAsync(db, tenant, parentId.Value).ConfigureAwait(false);
                if (parent is null)
                {
                    break;
                }
            }
        }
        // Java selectOne 的条件值为 null 时是 = NULL，没有匹配行；SqlSugar 会改写成 IS NULL，所以先返回
        if (request.<%Cs.TreeParent%> is null || request.<%Cs.TreeName%> is null)
        {
            return;
        }
        var same = await db.TenantQueryable<<%Cs.Class%>DO>(tenant)
            .Where(it => it.<%Cs.TreeParent%> == request.<%Cs.TreeParent%> && it.<%Cs.TreeName%> == request.<%Cs.TreeName%>)
            .Take(2).ToListAsync().ConfigureAwait(false);
        if (same.SingleOrDefault() is { } existing && existing.Id != id)
        {
            throw ServiceException.Of(<%Cs.Class%>ErrorCodes.NameDuplicate);
        }
    }

    public async Task<IReadOnlyList<<%Cs.Class%>RespVO>> Get<%Cs.Class%>ListAsync(TenantScope tenant, <%Cs.Class%>ListReqVO request)
<%else%>
    public async Task<PageResult<<%Cs.Class%>RespVO>> Get<%Cs.Class%>PageAsync(TenantScope tenant, <%Cs.Class%>PageReqVO request)
<%end%>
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
<%if IsTree%>
        var rows = await db.TenantQueryable<<%Cs.Class%>DO>(tenant)<%for c in Cs.PageColumns%><%c.QueryWhere%><%end%>
            .OrderBy(it => it.Id, OrderByType.Desc).ToListAsync().ConfigureAwait(false);
        return rows.Select(<%Cs.Class%>RespVO.Of).ToList();
<%else%>
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<<%Cs.Class%>DO>(tenant)<%for c in Cs.PageColumns%><%c.QueryWhere%><%end%>,
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(<%Cs.Class%>RespVO.Of);
<%end%>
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
<%for s in Cs.Subs%>

    private static <%s.JoinType%> <%s.Cs.Class%>Key(long id) => <%s.JoinFromMaster%>;

    private static <%s.JoinType%> <%s.Cs.Class%>QueryKey(<%s.JoinParamType%> parentId) => <%s.JoinFromParameter%>;

<%if Cs.HasErpSubs%>
    public async Task<PageResult<<%s.Cs.Class%>RespVO>> Get<%s.Cs.Class%>PageAsync(TenantScope tenant, PageParam page, <%s.JoinParamType%> parentId)
    {
        var db = dbFactory.Create();
        var key = <%s.Cs.Class%>QueryKey(parentId);
        var rows = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<<%s.Cs.Class%>DO>(tenant).Where(it => it.<%s.JoinProperty%> == key),
            page, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return rows.Map(<%s.Cs.Class%>RespVO.Of);
    }

    public async Task<<%s.Cs.Class%>RespVO?> Get<%s.Cs.Class%>Async(TenantScope tenant, long id)
    {
        var row = await dbFactory.Create().TenantQueryable<<%s.Cs.Class%>DO>(tenant).Where(it => it.Id == id).FirstAsync().ConfigureAwait(false);
        return row is null ? null : <%s.Cs.Class%>RespVO.Of(row);
    }

    public async Task Delete<%s.Cs.Class%>ListAsync(TenantScope tenant, long? operatorId, IReadOnlyList<long> ids)
    {
        if (ids.Count == 0)
        {
            return;
        }
        var list = ids.ToList();
        await dbFactory.Create().TenantUpdateable<<%s.Cs.Class%>DO>(tenant).Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<long> Create<%s.Cs.Class%>Async(TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request)
    {
        var db = dbFactory.Create();
<%else%>
    public async Task<<%s.LookupType%>> Get<%s.LookupName%>Async(TenantScope tenant, <%s.JoinParamType%> parentId)
    {
        var key = <%s.Cs.Class%>QueryKey(parentId);
        var rows = await dbFactory.Create().TenantQueryable<<%s.Cs.Class%>DO>(tenant).Where(it => it.<%s.JoinProperty%> == key).ToListAsync().ConfigureAwait(false);
<%if s.Many%>
        return rows.Select(<%s.Cs.Class%>RespVO.Of).ToList();
<%else%>
        return rows.SingleOrDefault() is { } row ? <%s.Cs.Class%>RespVO.Of(row) : null;
<%end%>
    }

    private async Task Save<%s.Cs.Class%>Async(ISqlSugarClient db, TenantScope tenant, long? operatorId, long id, <%s.SaveType%> children)
    {
<%if s.Many%>
        ArgumentNullException.ThrowIfNull(children);
        var key = <%s.Cs.Class%>Key(id);
        var previous = await db.TenantQueryable<<%s.Cs.Class%>DO>(tenant).Where(it => it.<%s.JoinProperty%> == key)
            .Select(it => it.Id).ToListAsync().ConfigureAwait(false);
        var removed = previous.ToHashSet();
        foreach (var child in children)
        {
<%if s.JoinPrimary%>
            child.Id = id;
<%end%>
            if (child.Id is { } childId && removed.Remove(childId))
            {
                await Update<%s.Cs.Class%>Async(db, tenant, operatorId, child, childId, key).ConfigureAwait(false);
            }
            else
            {
                await Insert<%s.Cs.Class%>Async(db, tenant, operatorId, child, id).ConfigureAwait(false);
            }
        }
        if (removed.Count > 0)
        {
            var ids = removed.ToList();
            await db.TenantUpdateable<<%s.Cs.Class%>DO>(tenant).Where(it => it.<%s.JoinProperty%> == key && ids.Contains(it.Id))
                .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
        }
<%else%>
        if (children is null)
        {
            return;
        }
        var key = <%s.Cs.Class%>Key(id);
<%if s.JoinPrimary%>
        children.Id = id;
<%end%>
        if (children.Id is { } childId && await db.TenantQueryable<<%s.Cs.Class%>DO>(tenant)
            .Where(it => it.<%s.JoinProperty%> == key && it.Id == childId).AnyAsync().ConfigureAwait(false))
        {
            await Update<%s.Cs.Class%>Async(db, tenant, operatorId, children, childId, key).ConfigureAwait(false);
        }
        else
        {
            await Insert<%s.Cs.Class%>Async(db, tenant, operatorId, children, id).ConfigureAwait(false);
        }
<%end%>
    }

    private async Task<long> Insert<%s.Cs.Class%>Async(ISqlSugarClient db, TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request, long id)
    {
<%end%>
<%if s.JoinPrimary && Cs.WritesSubs%>
        request.Id = id;
<%end%>
        var row = new <%s.Cs.Class%>DO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
<%for c in s.Cs.SaveColumns%>
<%if c.IsJoin && Cs.WritesSubs%>
            <%c.Property%> = <%s.Cs.Class%>Key(id),
<%else%>
            <%c.Property%> = <%c.SaveValue%>,
<%end%>
<%end%>
        };
<%if Cs.HasErpSubs && !s.Many%>
        // 同 Java selectOne：已有多行按系统异常<%if !s.JoinPrimary%>；关联字段为 null 时是 = NULL，没有匹配行<%end%>
        if (<%if !s.JoinPrimary%>row.<%s.JoinProperty%> is not null && <%end%>(await db.TenantQueryable<<%s.Cs.Class%>DO>(tenant)
            .Where(it => it.<%s.JoinProperty%> == row.<%s.JoinProperty%>).Take(2).ToListAsync().ConfigureAwait(false)).SingleOrDefault() is not null)
        {
            throw ServiceException.Of(<%Cs.Class%>ErrorCodes.<%s.Cs.Class%>Exists);
        }
<%end%>
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

<%if Cs.HasErpSubs%>
    public async Task Update<%s.Cs.Class%>Async(TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is not { } id || !await db.TenantQueryable<<%s.Cs.Class%>DO>(tenant).Where(it => it.Id == id).AnyAsync().ConfigureAwait(false))
        {
            throw ServiceException.Of(<%Cs.Class%>ErrorCodes.<%s.Cs.Class%>NotExists);
        }
        var update = db.TenantUpdateable<<%s.Cs.Class%>DO>(tenant);
<%else%>
    private async Task Update<%s.Cs.Class%>Async(ISqlSugarClient db, TenantScope tenant, long? operatorId, <%s.Cs.Class%>SaveReqVO request, long id, <%s.JoinType%> key)
    {
        var update = db.TenantUpdateable<<%s.Cs.Class%>DO>(tenant).Where(it => it.<%s.JoinProperty%> == key);
<%end%>
<%for c in s.Cs.SaveColumns%>
<%if Cs.HasErpSubs || !c.IsJoin%>
<%c.UpdateStatement%>
<%end%>
<%end%>
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }
<%end%>
<%if Cs.HasDecimalSave%>

    private static decimal? ParseDecimal(string? text) =>
        text is null ? null : decimal.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture);
<%end%>
<%if Cs.HasJsonQuery%>

    /// <summary>
    /// 集合字段（JSON 数组文本）包含某个元素，同 Java jsonArrayContains：整体等于 <c>[元素]</c>，或 LIKE 匹配首、中、尾。
    /// 首项的 <c>[</c> 写成 <c>_</c>（数组文本总以它开头）：SQL Server 的 LIKE 把 <c>[</c> 当作字符组，照写匹配不到。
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
            new(name + "_1", "_" + element + ",%"),
            new(name + "_2", "%," + element + ",%"),
            new(name + "_3", "%," + element + "]"),
        ];
    }
<%end%>
}

/// <summary>
/// 服务注册：在模块的注册扩展方法里调用 <c>services.Add<%Cs.Class%>()</c>，并在 RequiredColumns 里加上 <%Cs.TableNameXml%>。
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
