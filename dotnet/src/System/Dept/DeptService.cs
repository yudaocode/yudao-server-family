using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Dept;

/// <summary>
/// 部门服务，对应 Java DeptServiceImpl。
/// </summary>
public interface IDeptService
{
    /// <summary>DeptServiceImpl#createDept。</summary>
    Task<long> CreateDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, DeptSaveReqVO request);

    /// <summary>DeptServiceImpl#updateDept。</summary>
    Task UpdateDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, DeptSaveReqVO request);

    /// <summary>DeptServiceImpl#deleteDept。</summary>
    Task DeleteDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, long id);

    /// <summary>DeptServiceImpl#deleteDeptList。</summary>
    Task DeleteDeptListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, LongList ids);

    /// <summary>DeptServiceImpl#getDept。</summary>
    Task<DeptRespVO?> GetDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long id);

    /// <summary>DeptServiceImpl#getDeptList(DeptListReqVO)：按 sort 稳定排序。</summary>
    Task<IReadOnlyList<DeptRespVO>> GetDeptListAsync(TenantScope tenant, DataPermissionScope dataScope, DeptListReqVO request);

    /// <summary>开启状态的部门（DeptController#getSimpleDeptList）。</summary>
    Task<IReadOnlyList<DeptSimpleRespVO>> GetSimpleDeptListAsync(TenantScope tenant, DataPermissionScope dataScope);
}

/// <summary>
/// <see cref="IDeptService"/> 的实现。system_dept 带 tenant_id，并受部门数据权限（id 列）约束。
/// 与 Java 的差异：不实现 <c>dept_children_ids</c> 缓存（Java 用 Redis 缓存子部门编号，增删改时整体失效），每次查库。
/// </summary>
internal sealed class DeptService(DbFactory dbFactory, DeptRepository repository, AppClock clock) : IDeptService
{
    /// <summary>Java 遍历父子部门时的上限 Short.MAX_VALUE。</summary>
    private const int MaxDepth = short.MaxValue;

    public async Task<long> CreateDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, DeptSaveReqVO request)
    {
        var db = dbFactory.Create();
        var parentId = request.ParentId ?? SystemEnums.DeptParentIdRoot;
        await ValidateParentDeptAsync(db, tenant, dataScope, null, parentId).ConfigureAwait(false);
        await ValidateDeptNameUniqueAsync(db, tenant, dataScope, null, parentId, request.Name!).ConfigureAwait(false);
        var row = new DeptDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Name = request.Name!,
            ParentId = parentId,
            Sort = request.Sort!.Value,
            LeaderUserId = request.LeaderUserId,
            Phone = request.Phone,
            Email = request.Email,
            Status = request.Status!.Value,
        };
        // BeanUtils.toBean 复制 id：请求带编号时照写（见 TenantQueries.InsertAsync 的说明）
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>只写非 null 的字段（updateById）；id 为 null 时 MyBatis-Plus 不更新任何行。</summary>
    public async Task UpdateDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, DeptSaveReqVO request)
    {
        var db = dbFactory.Create();
        var parentId = request.ParentId ?? SystemEnums.DeptParentIdRoot;
        await ValidateDeptExistsAsync(db, tenant, dataScope, request.Id).ConfigureAwait(false);
        await ValidateParentDeptAsync(db, tenant, dataScope, request.Id, parentId).ConfigureAwait(false);
        await ValidateDeptNameUniqueAsync(db, tenant, dataScope, request.Id, parentId, request.Name!).ConfigureAwait(false);
        if (request.Id is not { } id)
        {
            return;
        }
        await repository.UpdateByIdAsync(db, tenant, dataScope, id, request, parentId, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateDeptExistsAsync(db, tenant, dataScope, id).ConfigureAwait(false);
        if (await repository.SelectCountByParentIdAsync(db, tenant, dataScope, id).ConfigureAwait(false) > 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.DeptExitsChildren);
        }
        await repository.DeleteByIdsAsync(db, tenant, dataScope, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>
    /// 先按顺序校验每个部门在数据权限范围内（跨租户访问与关闭数据权限时跳过；null 成员只在全部数据权限时通过，否则报
    /// 「部门(null)不在…」），再逐个检查子部门（null 按 parent_id = NULL 计数为 0），删除时 null 成员匹配不到行。
    /// </summary>
    public async Task DeleteDeptListAsync(TenantScope tenant, DataPermissionScope dataScope, long? operatorId, LongList ids)
    {
        foreach (var id in ids.BeforeNull)
        {
            if (!dataScope.AllowsDept(id))
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptNotInScope, id);
            }
        }
        if (ids.HasNull && !dataScope.AllowsNullDept)
        {
            throw ServiceException.Of(ErrorCodeConstants.DeptNotInScope, (object?)null);
        }
        foreach (var id in ids.Values.Skip(ids.BeforeNull.Count))
        {
            if (!dataScope.AllowsDept(id))
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptNotInScope, id);
            }
        }
        var db = dbFactory.Create();
        foreach (var id in ids.Values)
        {
            if (await repository.SelectCountByParentIdAsync(db, tenant, dataScope, id).ConfigureAwait(false) > 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptExitsChildren);
            }
        }
        await repository.DeleteByIdsAsync(db, tenant, dataScope, ids.Values, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<DeptRespVO?> GetDeptAsync(TenantScope tenant, DataPermissionScope dataScope, long id)
    {
        var row = await repository.SelectByIdAsync(dbFactory.Create(), tenant, dataScope, id).ConfigureAwait(false);
        return row is null ? null : DeptRespVO.Of(row);
    }

    public async Task<IReadOnlyList<DeptRespVO>> GetDeptListAsync(TenantScope tenant, DataPermissionScope dataScope, DeptListReqVO request)
    {
        var rows = await GetDeptListAsync(tenant, dataScope, request.Name, request.Status).ConfigureAwait(false);
        return rows.Select(DeptRespVO.Of).ToList();
    }

    public async Task<IReadOnlyList<DeptSimpleRespVO>> GetSimpleDeptListAsync(TenantScope tenant, DataPermissionScope dataScope)
    {
        var rows = await GetDeptListAsync(tenant, dataScope, null, SystemEnums.StatusEnable).ConfigureAwait(false);
        return rows.Select(DeptSimpleRespVO.Of).ToList();
    }

    /// <summary>DeptMapper#selectList(reqVO) 后按 sort 稳定排序（List#sort 是稳定排序）。</summary>
    internal async Task<List<DeptDO>> GetDeptListAsync(TenantScope tenant, DataPermissionScope dataScope, string? name, int? status)
    {
        var rows = await repository.SelectListAsync(dbFactory.Create(), tenant, dataScope, name, status).ConfigureAwait(false);
        return rows.OrderBy(row => row.Sort).ToList();
    }

    /// <summary>DeptService#getDeptList(ids)，按主键升序。</summary>
    internal Task<List<DeptDO>> GetDeptListAsync(ISqlSugarClient? db, TenantScope tenant, DataPermissionScope dataScope, IReadOnlyCollection<long> ids) =>
        ids.Count == 0 ? Task.FromResult(new List<DeptDO>()) : repository.SelectByIdsAsync(db ?? dbFactory.Create(), tenant, dataScope, ids.Distinct().ToList());

    /// <summary>
    /// DeptServiceImpl#getChildDeptIdListFromCache（@DataPermission(enable = false)）：逐层取子部门编号，不缓存。
    /// </summary>
    internal Task<List<long>> GetChildDeptIdListAsync(TenantScope tenant, long id) =>
        GetChildDeptIdListAsync(tenant, DataPermissionScope.Ignore("DeptServiceImpl#getChildDeptIdListFromCache @DataPermission(enable = false)"), id);

    /// <summary>DeptServiceImpl#getChildDeptList(id)：逐层取子部门编号，每层查询受数据权限约束（查不到的层之下不再展开）。</summary>
    internal async Task<List<long>> GetChildDeptIdListAsync(TenantScope tenant, DataPermissionScope dataScope, long id)
    {
        var db = dbFactory.Create();
        var result = new List<long>();
        List<long> parentIds = [id];
        for (var i = 0; i < MaxDepth; i++)
        {
            var rows = await repository.SelectListByParentIdsAsync(db, tenant, dataScope, parentIds).ConfigureAwait(false);
            if (rows.Count == 0)
            {
                break;
            }
            parentIds = rows.Select(row => row.Id).ToList();
            result.AddRange(parentIds);
        }
        return result;
    }

    /// <summary>DeptServiceImpl#validateDeptList：每个部门存在且开启。</summary>
    internal async Task ValidateDeptListAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, IReadOnlyCollection<long> ids)
    {
        if (ids.Count == 0)
        {
            return;
        }
        var depts = (await GetDeptListAsync(db, tenant, dataScope, ids).ConfigureAwait(false)).ToDictionary(row => row.Id);
        foreach (var id in ids)
        {
            if (!depts.TryGetValue(id, out var dept))
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptNotFound);
            }
            if (dept.Status != SystemEnums.StatusEnable)
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptNotEnable, dept.Name);
            }
        }
    }

    private async Task ValidateDeptExistsAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long? id)
    {
        if (id is not { } value)
        {
            return;
        }
        if (await repository.SelectByIdAsync(db, tenant, dataScope, value).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.DeptNotFound);
        }
    }

    /// <summary>DeptServiceImpl#validateParentDept：父部门存在，且不能是自己或自己的子部门。</summary>
    private async Task ValidateParentDeptAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long? id, long parentId)
    {
        if (parentId == SystemEnums.DeptParentIdRoot)
        {
            return;
        }
        if (id == parentId)
        {
            throw ServiceException.Of(ErrorCodeConstants.DeptParentError);
        }
        var parent = await repository.SelectByIdAsync(db, tenant, dataScope, parentId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.DeptParentNotExits);
        if (id is null)
        {
            return;
        }
        for (var i = 0; i < MaxDepth; i++)
        {
            parentId = parent.ParentId;
            if (parentId == id)
            {
                throw ServiceException.Of(ErrorCodeConstants.DeptParentIsChild);
            }
            if (parentId == SystemEnums.DeptParentIdRoot)
            {
                break;
            }
            var next = await repository.SelectByIdAsync(db, tenant, dataScope, parentId).ConfigureAwait(false);
            if (next is null)
            {
                break;
            }
            parent = next;
        }
    }

    private async Task ValidateDeptNameUniqueAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long? id, long parentId, string name)
    {
        var dept = await repository.SelectByParentIdAndNameAsync(db, tenant, dataScope, parentId, name).ConfigureAwait(false);
        if (dept is not null && (id is null || dept.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.DeptNameDuplicate);
        }
    }
}

/// <summary>
/// 部门查询，对应 Java DeptMapper。system_dept 带 tenant_id，并受部门数据权限（id 列）约束：查询、计数、更新与删除都加两种条件。
/// </summary>
internal sealed class DeptRepository
{
    private static ISugarQueryable<DeptDO> Query(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope) =>
        db.TenantQueryable<DeptDO>(tenant).DataScope(dataScope, "id", null);

    public async Task<DeptDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long id)
    {
        var rows = await Query(db, tenant, dataScope).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public Task<List<DeptDO>> SelectByIdsAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, List<long> ids) =>
        Query(db, tenant, dataScope).Where(it => ids.Contains(it.Id)).OrderBy(it => it.Id).ToListAsync();

    /// <summary>DeptMapper#selectList(DeptListReqVO)：likeIfPresent(name)、eqIfPresent(status)，MyBatis 不排序，这里按主键取出。</summary>
    public Task<List<DeptDO>> SelectListAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, string? name, int? status) =>
        Query(db, tenant, dataScope)
            .WhereIF(StringUtils.HasText(name), it => it.Name.Contains(name!))
            .WhereIF(status is not null, it => it.Status == status)
            .OrderBy(it => it.Id).ToListAsync();

    /// <summary>DeptMapper#selectByParentIdAndName（selectOne 多于一行时 Java 报错，这里取第一行，见差异记录）。</summary>
    public async Task<DeptDO?> SelectByParentIdAndNameAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long parentId, string name)
    {
        var rows = await Query(db, tenant, dataScope).Where(it => it.ParentId == parentId && it.Name == name).OrderBy(it => it.Id).Take(1)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public Task<int> SelectCountByParentIdAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long parentId) =>
        Query(db, tenant, dataScope).Where(it => it.ParentId == parentId).CountAsync();

    public Task<List<DeptDO>> SelectListByParentIdsAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, List<long> parentIds) =>
        parentIds.Count == 0
            ? Task.FromResult(new List<DeptDO>())
            : Query(db, tenant, dataScope).Where(it => parentIds.Contains(it.ParentId)).OrderBy(it => it.Id).ToListAsync();

    /// <summary>updateById：name、parent_id、sort、status 必写，leader_user_id、phone、email 只写非 null 的值。</summary>
    public Task<int> UpdateByIdAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, long id, DeptSaveReqVO request,
        long parentId, DateTime now, long? operatorId)
    {
        var name = request.Name!;
        var sort = request.Sort!.Value;
        var status = request.Status!.Value;
        var update = db.TenantUpdateable<DeptDO>(tenant).DataScope(dataScope, "id", null)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.ParentId == parentId)
            .SetColumns(it => it.Sort == sort)
            .SetColumns(it => it.Status == status);
        if (request.LeaderUserId is { } leader)
        {
            update = update.SetColumns(it => it.LeaderUserId == leader);
        }
        if (request.Phone is { } phone)
        {
            update = update.SetColumns(it => it.Phone == phone);
        }
        if (request.Email is { } email)
        {
            update = update.SetColumns(it => it.Email == email);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteByIdsAsync(ISqlSugarClient db, TenantScope tenant, DataPermissionScope dataScope, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.TenantUpdateable<DeptDO>(tenant).DataScope(dataScope, "id", null).Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }
}
