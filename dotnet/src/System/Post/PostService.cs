using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Post;

/// <summary>
/// 岗位服务，对应 Java PostServiceImpl。
/// </summary>
public interface IPostService
{
    Task<long> CreatePostAsync(TenantScope tenant, long? operatorId, PostSaveReqVO request);

    Task UpdatePostAsync(TenantScope tenant, long? operatorId, PostSaveReqVO request);

    Task DeletePostAsync(TenantScope tenant, long? operatorId, long id);

    /// <summary>PostServiceImpl#deletePostList：直接 deleteByIds，不校验存在；null 成员匹配不到行。</summary>
    Task DeletePostListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<PostRespVO?> GetPostAsync(TenantScope tenant, long id);

    /// <summary>开启状态的岗位，按 sort 稳定排序（PostController#getSimplePostList）。</summary>
    Task<IReadOnlyList<PostSimpleRespVO>> GetSimplePostListAsync(TenantScope tenant);

    Task<PageResult<PostRespVO>> GetPostPageAsync(TenantScope tenant, PostPageReqVO request);
}

/// <summary>
/// <see cref="IPostService"/> 的实现。system_post、system_user_post 按租户隔离，不受部门数据权限约束。
/// </summary>
internal sealed class PostService(DbFactory dbFactory, PostRepository repository, AppClock clock) : IPostService
{
    public async Task<long> CreatePostAsync(TenantScope tenant, long? operatorId, PostSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidatePostForCreateOrUpdateAsync(db, tenant, null, request.Name!, request.Code!).ConfigureAwait(false);
        var row = new PostDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Name = request.Name!,
            Code = request.Code!,
            Sort = request.Sort!.Value,
            // system_post.status NOT NULL 且没有默认值：Java 插入 null 时写库失败，按系统异常返回
            Status = request.Status ?? throw new InvalidOperationException("system_post.status 不能为 null"),
            Remark = request.Remark,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdatePostAsync(TenantScope tenant, long? operatorId, PostSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidatePostForCreateOrUpdateAsync(db, tenant, request.Id, request.Name!, request.Code!).ConfigureAwait(false);
        if (request.Id is { } id)
        {
            await repository.UpdateByIdAsync(db, tenant, id, request, clock.Now(), operatorId).ConfigureAwait(false);
        }
    }

    public async Task DeletePostAsync(TenantScope tenant, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidatePostExistsAsync(db, tenant, id).ConfigureAwait(false);
        await repository.DeleteByIdsAsync(db, tenant, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public Task DeletePostListAsync(TenantScope tenant, long? operatorId, LongList ids) =>
        repository.DeleteByIdsAsync(dbFactory.Create(), tenant, ids.Values, clock.Now(), operatorId);

    public async Task<PostRespVO?> GetPostAsync(TenantScope tenant, long id)
    {
        var row = await repository.SelectByIdAsync(dbFactory.Create(), tenant, id).ConfigureAwait(false);
        return row is null ? null : PostRespVO.Of(row);
    }

    public async Task<IReadOnlyList<PostSimpleRespVO>> GetSimplePostListAsync(TenantScope tenant)
    {
        var rows = await repository.SelectListAsync(dbFactory.Create(), tenant, null, [CommonStatus.Enable]).ConfigureAwait(false);
        return rows.OrderBy(row => row.Sort).Select(PostSimpleRespVO.Of).ToList();
    }

    public async Task<PageResult<PostRespVO>> GetPostPageAsync(TenantScope tenant, PostPageReqVO request)
    {
        var page = await repository.SelectPageAsync(dbFactory.Create(), tenant, request).ConfigureAwait(false);
        return page.Map(PostRespVO.Of);
    }

    /// <summary>PostServiceImpl#validatePostList：每个岗位存在且开启。</summary>
    internal async Task ValidatePostListAsync(ISqlSugarClient db, TenantScope tenant, IReadOnlyCollection<long> ids)
    {
        if (ids.Count == 0)
        {
            return;
        }
        var posts = (await repository.SelectListAsync(db, tenant, ids.Distinct().ToList(), null).ConfigureAwait(false)).ToDictionary(row => row.Id);
        foreach (var id in ids)
        {
            if (!posts.TryGetValue(id, out var post))
            {
                throw ServiceException.Of(ErrorCodeConstants.PostNotFound);
            }
            if (post.Status != CommonStatus.Enable)
            {
                throw ServiceException.Of(ErrorCodeConstants.PostNotEnable, post.Name);
            }
        }
    }

    private async Task ValidatePostForCreateOrUpdateAsync(ISqlSugarClient db, TenantScope tenant, long? id, string name, string code)
    {
        if (id is { } value)
        {
            await ValidatePostExistsAsync(db, tenant, value).ConfigureAwait(false);
        }
        // PostMapper#selectByName、selectByCode：selectOne，多行按系统异常
        var byName = await db.TenantQueryable<PostDO>(tenant).Where(it => it.Name == name).OrderBy(it => it.Id).SelectOneAsync("岗位名称")
            .ConfigureAwait(false);
        if (byName is not null && (id is null || byName.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.PostNameDuplicate);
        }
        var byCode = await db.TenantQueryable<PostDO>(tenant).Where(it => it.Code == code).OrderBy(it => it.Id).SelectOneAsync("岗位编码")
            .ConfigureAwait(false);
        if (byCode is not null && (id is null || byCode.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.PostCodeDuplicate);
        }
    }

    private async Task ValidatePostExistsAsync(ISqlSugarClient db, TenantScope tenant, long id)
    {
        if (await repository.SelectByIdAsync(db, tenant, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.PostNotFound);
        }
    }
}

/// <summary>
/// 岗位查询，对应 Java PostMapper。
/// </summary>
internal sealed class PostRepository
{
    public async Task<PostDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, long id) =>
        await SelectFirstAsync(db, tenant, it => it.Id == id).ConfigureAwait(false);

    /// <summary>按条件取第一行（只用于按主键查询；按名称、编码查重走 <see cref="SelectOneQueries"/>）。</summary>
    public async Task<PostDO?> SelectFirstAsync(ISqlSugarClient db, TenantScope tenant, global::System.Linq.Expressions.Expression<Func<PostDO, bool>> where)
    {
        var rows = await db.TenantQueryable<PostDO>(tenant).Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>PostMapper#selectList(ids, statuses)：inIfPresent，按主键升序。</summary>
    public Task<List<PostDO>> SelectListAsync(ISqlSugarClient db, TenantScope tenant, List<long>? ids, List<int>? statuses) =>
        db.TenantQueryable<PostDO>(tenant)
            .WhereIF(ids is { Count: > 0 }, it => ids!.Contains(it.Id))
            .WhereIF(statuses is { Count: > 0 }, it => statuses!.Contains(it.Status))
            .OrderBy(it => it.Id).ToListAsync();

    /// <summary>PostMapper#selectPage：likeIfPresent(code、name)、eqIfPresent(status)，按 id 倒序。</summary>
    public Task<PageResult<PostDO>> SelectPageAsync(ISqlSugarClient db, TenantScope tenant, PostPageReqVO request) =>
        PageQueries.SelectPageAsync(
            () => db.TenantQueryable<PostDO>(tenant)
                .WhereIF(StringUtils.HasText(request.Code), it => it.Code.Contains(request.Code!))
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));

    /// <summary>updateById：name、code、sort 必写，status、remark 只写非 null 的值。</summary>
    public Task<int> UpdateByIdAsync(ISqlSugarClient db, TenantScope tenant, long id, PostSaveReqVO request, DateTime now, long? operatorId)
    {
        var name = request.Name!;
        var code = request.Code!;
        var sort = request.Sort!.Value;
        var update = db.TenantUpdateable<PostDO>(tenant)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Code == code)
            .SetColumns(it => it.Sort == sort);
        if (request.Status is { } status)
        {
            update = update.SetColumns(it => it.Status == status);
        }
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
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
        return db.TenantUpdateable<PostDO>(tenant).Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }
}
