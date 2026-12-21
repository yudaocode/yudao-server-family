using System.Globalization;
using System.Linq.Expressions;
using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Permission.Role;

/// <summary>
/// 角色服务，对应 Java RoleServiceImpl。创建、更新、删除在提交后写操作日志（「SYSTEM 角色」）；Java 的 role 缓存这里不存在。
/// </summary>
public interface IRoleService
{
    Task<long> CreateRoleAsync(TenantScope tenant, OperateLogRequest operation, RoleSaveReqVO request);

    Task UpdateRoleAsync(TenantScope tenant, OperateLogRequest operation, RoleSaveReqVO request);

    Task DeleteRoleAsync(TenantScope tenant, OperateLogRequest operation, long id);

    /// <summary>
    /// RoleServiceImpl#deleteRoleList：没有操作日志。ids 含 null 成员时 Java 按顺序校验到 null 报「角色不存在」（selectById(null)
    /// 为 null），之前的成员照常校验。
    /// </summary>
    Task DeleteRoleListAsync(TenantScope tenant, long? operatorId, LongList ids);

    Task<RoleRespVO?> GetRoleAsync(TenantScope tenant, long id);

    Task<PageResult<RoleRespVO>> GetRolePageAsync(TenantScope tenant, RolePageReqVO request);

    /// <summary>开启的角色，按 sort 稳定排序（RoleController#getSimpleRoleList，输出 RoleRespVO）。</summary>
    Task<IReadOnlyList<RoleRespVO>> GetSimpleRoleListAsync(TenantScope tenant);
}

/// <summary>
/// <see cref="IRoleService"/> 的实现。名称、标识查重照 Java selectOne，多行按系统异常。
/// </summary>
internal sealed class RoleService(DbFactory dbFactory, OperateLogDispatcher operateLogs, AppClock clock) : IRoleService
{
    internal const string LogType = "SYSTEM 角色";

    public async Task<long> CreateRoleAsync(TenantScope tenant, OperateLogRequest operation, RoleSaveReqVO request)
    {
        var (id, record) = await dbFactory.InTransactionAsync(tx => CreateRoleAsync(tx, tenant, operation.UserId, request, null))
            .ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
        return id;
    }

    /// <summary>
    /// RoleServiceImpl#createRole：在调用方事务里插入角色，返回编号与「创建角色」操作日志。roleType 为 null 时为自定义角色；
    /// status 为 null 时为开启；数据范围固定为全部。请求带 id 时照 BeanUtils.toBean 写入该编号。
    /// </summary>
    internal async Task<(long Id, OperateLogRecord Record)> CreateRoleAsync(ISqlSugarClient tx, TenantScope tenant, long? operatorId,
        RoleSaveReqVO request, int? roleType)
    {
        await ValidateRoleDuplicateAsync(tx, tenant, request.Name, request.Code, null).ConfigureAwait(false);
        var row = new RoleDO
        {
            Id = request.Id ?? 0,
            TenantId = tenant.InsertId,
            Name = request.Name!,
            Code = request.Code!,
            Sort = request.Sort ?? 0,
            Status = request.Status ?? CommonStatus.Enable,
            Type = roleType ?? RoleType.Custom,
            Remark = request.Remark,
            DataScope = DataScope.All,
        };
        var id = await tx.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
        return (id, new OperateLogRecord(LogType, "创建角色", id, $"创建了角色【{row.Name}】"));
    }

    /// <summary>
    /// RoleServiceImpl#updateRole：只写非 null 的字段；操作日志的角色名取修改前的值，差异按 RoleSaveReqVO 的 @DiffLogField 字段比较
    /// 修改前的角色与请求。Java 没有事务，这里把校验与更新放在一个事务里。
    /// </summary>
    public async Task UpdateRoleAsync(TenantScope tenant, OperateLogRequest operation, RoleSaveReqVO request)
    {
        var record = await dbFactory.InTransactionAsync(async tx =>
        {
            var old = await ValidateRoleForUpdateAsync(tx, tenant, request.Id).ConfigureAwait(false);
            await ValidateRoleDuplicateAsync(tx, tenant, request.Name, request.Code, old.Id).ConfigureAwait(false);
            var update = tx.TenantUpdateable<RoleDO>(tenant);
            if (request.Name is { } name)
            {
                update = update.SetColumns(it => it.Name == name);
            }
            if (request.Code is { } code)
            {
                update = update.SetColumns(it => it.Code == code);
            }
            if (request.Sort is { } sort)
            {
                update = update.SetColumns(it => it.Sort == sort);
            }
            if (request.Status is { } status)
            {
                update = update.SetColumns(it => it.Status == status);
            }
            if (request.Remark is { } remark)
            {
                update = update.SetColumns(it => it.Remark == remark);
            }
            var id = old.Id;
            await update.UpdateFill(clock.Now(), operation.UserId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            var diff = new OperateLogDiff()
                .Scalar("name", "角色名称", old.Name, request.Name)
                .Scalar("code", "角色标志", old.Code, request.Code)
                .Scalar("sort", "显示顺序", Text(old.Sort), Text(request.Sort))
                .Scalar("status", "状态", Text(old.Status), Text(request.Status))
                .Scalar("remark", "备注", old.Remark, request.Remark);
            return new OperateLogRecord(LogType, "更新角色", id, $"更新了角色【{old.Name}】: {diff}");
        }).ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
    }

    /// <summary>RoleServiceImpl#deleteRole：同一事务里删除角色及其用户、菜单授权，提交后写「删除角色」操作日志。</summary>
    public async Task DeleteRoleAsync(TenantScope tenant, OperateLogRequest operation, long id)
    {
        var record = await dbFactory.InTransactionAsync(async tx =>
        {
            var role = await ValidateRoleForUpdateAsync(tx, tenant, id).ConfigureAwait(false);
            await tx.TenantUpdateable<RoleDO>(tenant).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operation.UserId)
                .ConfigureAwait(false);
            await ProcessRoleDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            return new OperateLogRecord(LogType, "删除角色", id, $"删除了角色【{role.Name}】");
        }).ConfigureAwait(false);
        await DispatchAsync(tenant, operation, record).ConfigureAwait(false);
    }

    public Task DeleteRoleListAsync(TenantScope tenant, long? operatorId, LongList ids) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            foreach (var id in ids.BeforeNull)
            {
                await ValidateRoleForUpdateAsync(tx, tenant, id).ConfigureAwait(false);
            }
            if (ids.HasNull)
            {
                throw ServiceException.Of(ErrorCodeConstants.RoleNotExists);
            }
            var list = ids.Values.ToList();
            if (list.Count == 0)
            {
                return true;
            }
            await tx.TenantUpdateable<RoleDO>(tenant).Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
                .ConfigureAwait(false);
            foreach (var id in list)
            {
                await ProcessRoleDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            }
            return true;
        });

    public async Task<RoleRespVO?> GetRoleAsync(TenantScope tenant, long id)
    {
        var row = await SelectFirstAsync(dbFactory.Create(), tenant, it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : RoleRespVO.Of(row);
    }

    /// <summary>RoleMapper#selectPage：likeIfPresent(name、code)、eqIfPresent(status)、betweenIfPresent(createTime)，按 sort 升序。</summary>
    public async Task<PageResult<RoleRespVO>> GetRolePageAsync(TenantScope tenant, RolePageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<RoleDO>(tenant)
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(StringUtils.HasText(request.Code), it => it.Code.Contains(request.Code!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Sort).OrderBy(it => it.Id)).ConfigureAwait(false);
        return page.Map(RoleRespVO.Of);
    }

    public async Task<IReadOnlyList<RoleRespVO>> GetSimpleRoleListAsync(TenantScope tenant)
    {
        var rows = await dbFactory.Create().TenantQueryable<RoleDO>(tenant).Where(it => it.Status == CommonStatus.Enable)
            .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        return rows.OrderBy(row => row.Sort).Select(RoleRespVO.Of).ToList();
    }

    /// <summary>
    /// RoleServiceImpl#updateRoleDataScope：先校验角色存在且不是内置角色；deptIds 为 null（JSON 显式 null）时不改该列；
    /// 含 null 成员时照 Java 原样存进 JSON 列（RoleDO.java:75、PermissionServiceImpl.java:270，如 <c>[null]</c>）；不写操作日志。
    /// </summary>
    internal async Task UpdateRoleDataScopeAsync(TenantScope tenant, long? operatorId, long id, int dataScope, IReadOnlyList<long?>? deptIds)
    {
        var db = dbFactory.Create();
        await ValidateRoleForUpdateAsync(db, tenant, id).ConfigureAwait(false);
        var update = db.TenantUpdateable<RoleDO>(tenant).SetColumns(it => it.DataScope == dataScope);
        if (deptIds is not null)
        {
            var text = JsonLongSet.FormatWithNulls(HashSetUtils.OrderWithNulls(deptIds));
            update = update.SetColumns(it => it.DataScopeDeptIds == text);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>RoleServiceImpl#validateRoleList：每个角色存在且开启。</summary>
    internal static async Task ValidateRoleListAsync(ISqlSugarClient db, TenantScope tenant, IReadOnlyCollection<long> ids)
    {
        if (ids.Count == 0)
        {
            return;
        }
        var list = ids.Distinct().ToList();
        var roles = (await db.TenantQueryable<RoleDO>(tenant).Where(it => list.Contains(it.Id)).ToListAsync().ConfigureAwait(false))
            .ToDictionary(role => role.Id);
        foreach (var id in ids)
        {
            if (!roles.TryGetValue(id, out var role))
            {
                throw ServiceException.Of(ErrorCodeConstants.RoleNotExists);
            }
            if (role.Status != CommonStatus.Enable)
            {
                throw ServiceException.Of(ErrorCodeConstants.RoleIsDisable, role.Name);
            }
        }
    }

    /// <summary>
    /// PermissionServiceImpl#processRoleDeleted：删除角色的用户授权与菜单授权（delete(Wrapper)，不补更新人）。
    /// </summary>
    private static async Task ProcessRoleDeletedAsync(ISqlSugarClient tx, TenantScope tenant, long roleId)
    {
        await tx.TenantUpdateable<UserRoleDO>(tenant).Where(it => it.RoleId == roleId).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
        await tx.TenantUpdateable<RoleMenuDO>(tenant).Where(it => it.RoleId == roleId).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
    }

    /// <summary>RoleServiceImpl#validateRoleDuplicate：不能用超级管理员标识；名称唯一；标识有文本时唯一。</summary>
    private static async Task ValidateRoleDuplicateAsync(ISqlSugarClient db, TenantScope tenant, string? name, string? code, long? id)
    {
        if (code == RoleCode.SuperAdmin)
        {
            throw ServiceException.Of(ErrorCodeConstants.RoleAdminCodeError, code);
        }
        // RoleMapper#selectByName、selectByCode：selectOne，多行按系统异常
        var byName = await db.TenantQueryable<RoleDO>(tenant).Where(it => it.Name == name).OrderBy(it => it.Id).SelectOneAsync("角色名称")
            .ConfigureAwait(false);
        if (byName is not null && byName.Id != id)
        {
            throw ServiceException.Of(ErrorCodeConstants.RoleNameDuplicate, name);
        }
        if (!StringUtils.HasText(code))
        {
            return;
        }
        var byCode = await db.TenantQueryable<RoleDO>(tenant).Where(it => it.Code == code).OrderBy(it => it.Id).SelectOneAsync("角色标识")
            .ConfigureAwait(false);
        if (byCode is not null && byCode.Id != id)
        {
            throw ServiceException.Of(ErrorCodeConstants.RoleCodeDuplicate, code);
        }
    }

    /// <summary>RoleServiceImpl#validateRoleForUpdate：存在（id 为 null 时同样不存在）且不是系统内置角色。</summary>
    private static async Task<RoleDO> ValidateRoleForUpdateAsync(ISqlSugarClient db, TenantScope tenant, long? id)
    {
        var role = id is { } value ? await SelectFirstAsync(db, tenant, it => it.Id == value).ConfigureAwait(false) : null;
        if (role is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.RoleNotExists);
        }
        if (role.Type == RoleType.System)
        {
            throw ServiceException.Of(ErrorCodeConstants.RoleCanNotUpdateSystemTypeRole);
        }
        return role;
    }

    /// <summary>按条件取第一行（按主键查询；按名称、标识查重走 <see cref="SelectOneQueries"/>）。</summary>
    internal static async Task<RoleDO?> SelectFirstAsync(ISqlSugarClient db, TenantScope tenant, Expression<Func<RoleDO, bool>> where)
    {
        var rows = await db.TenantQueryable<RoleDO>(tenant).Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private Task DispatchAsync(TenantScope tenant, OperateLogRequest operation, OperateLogRecord record) =>
        tenant.IsIgnore ? Task.CompletedTask : operateLogs.DispatchAsync(tenant.Id, operation, record);

    private static string? Text(int? value) => value?.ToString(CultureInfo.InvariantCulture);
}
