using System.Data;
using SqlSugar;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Permission.Menu;
using Yudao.Module.System.Permission.Role;

namespace Yudao.Module.System.Permission.Grant;

/// <summary>
/// 角色与菜单、用户与角色的授权，对应 Java PermissionController + PermissionServiceImpl 的分配部分。不校验角色、菜单、用户是否存在
/// （与 Java 一致）。Java 的 user_role_ids、menu_role_ids 等缓存这里不存在。
/// </summary>
public interface IPermissionAssignService
{
    /// <summary>PermissionServiceImpl#getRoleMenuListByRoleId：角色是超级管理员（不看状态）时为全部菜单；按 Java HashSet 顺序。</summary>
    Task<IReadOnlyList<long>> GetRoleMenuIdsAsync(TenantScope tenant, long roleId);

    /// <summary>
    /// PermissionController#assignRoleMenu：按当前租户可用的菜单过滤（系统租户过滤掉不存在的菜单），再按差集新增、删除角色菜单。
    /// </summary>
    Task AssignRoleMenuAsync(TenantScope tenant, long? operatorId, PermissionAssignRoleMenuReqVO request);

    /// <summary>PermissionServiceImpl#assignRoleDataScope → RoleServiceImpl#updateRoleDataScope。</summary>
    Task AssignRoleDataScopeAsync(TenantScope tenant, long? operatorId, PermissionAssignRoleDataScopeReqVO request);

    /// <summary>PermissionServiceImpl#getUserRoleIdListByUserId：按 Java HashSet 顺序。</summary>
    Task<IReadOnlyList<long>> GetUserRoleIdsAsync(TenantScope tenant, long userId);

    /// <summary>PermissionServiceImpl#assignUserRole（@DSTransactional）。</summary>
    Task AssignUserRoleAsync(TenantScope tenant, long? operatorId, PermissionAssignUserRoleReqVO request);
}

/// <summary>
/// <see cref="IPermissionAssignService"/> 的实现。
/// </summary>
internal sealed class PermissionAssignService(DbFactory dbFactory, RoleService roleService, AppClock clock) : IPermissionAssignService
{
    public async Task<IReadOnlyList<long>> GetRoleMenuIdsAsync(TenantScope tenant, long roleId) =>
        await RoleMenuIdsAsync(dbFactory.Create(), tenant, roleId).ConfigureAwait(false);

    /// <summary>PermissionServiceImpl#getRoleMenuListByRoleId，在调用方的连接（或事务）上查询。</summary>
    internal static async Task<List<long>> RoleMenuIdsAsync(ISqlSugarClient db, TenantScope tenant, long roleId)
    {
        var role = await RoleService.SelectFirstAsync(db, tenant, it => it.Id == roleId).ConfigureAwait(false);
        if (role is not null && role.Code == RoleCode.SuperAdmin)
        {
            return HashSetUtils.Order(await db.QueryableNoTenant<MenuDO>().OrderBy(it => it.Id).Select(it => it.Id).ToListAsync()
                .ConfigureAwait(false));
        }
        return HashSetUtils.Order(await db.TenantQueryable<RoleMenuDO>(tenant).Where(it => it.RoleId == roleId).OrderBy(it => it.Id)
            .Select(it => it.MenuId).ToListAsync().ConfigureAwait(false));
    }

    /// <summary>
    /// 一致性（.NET 增强，与 Go 参照一致；Java 在事务外过滤）：READ COMMITTED 事务里先对租户行、套餐行加共享锁再读菜单范围，然后写
    /// 角色菜单，与租户换套餐、套餐改菜单（先持有对应行的写锁）串行。menuIds 显式 null 时 Java 在 removeIf 上 NPE，按系统异常。
    /// </summary>
    public Task AssignRoleMenuAsync(TenantScope tenant, long? operatorId, PermissionAssignRoleMenuReqVO request) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            var allowed = await MenuService.TenantMenuIdsAsync(tx, tenant, lockShared: true).ConfigureAwait(false);
            if (request.MenuIds is not { } menuIds)
            {
                throw new InvalidOperationException("menuIds 为 null（Java removeIf NPE）");
            }
            // removeIf(!CollUtil.contains(menuIds, menuId))：请求里的 null 只有在租户菜单范围（套餐历史数据）也含 null 时才保留，
            // 保留下来的 null 在 insertBatch 时让 role_menu.menu_id 为 NULL 失败（AssignRoleMenuAsync 里按系统异常回滚）
            var filtered = menuIds.Where(allowed.Contains);
            await AssignRoleMenuAsync(tx, tenant, operatorId, request.RoleId!.Value, filtered).ConfigureAwait(false);
            return true;
        }, IsolationLevel.ReadCommitted);

    /// <summary>
    /// 数据权限部门含 null 成员：Java 会把 null 存进 JSON 列，这里不保存 null 成员，按系统异常拒绝（与 Go 参照一致，见差异记录）；
    /// 拒绝放在角色存在、非内置的校验之后（RoleServiceImpl#updateRoleDataScope 先 validateRoleForUpdate）。
    /// </summary>
    public Task AssignRoleDataScopeAsync(TenantScope tenant, long? operatorId, PermissionAssignRoleDataScopeReqVO request) =>
        roleService.UpdateRoleDataScopeAsync(tenant, operatorId, request.RoleId!.Value, request.DataScope!.Value, request.DataScopeDeptIds);

    public async Task<IReadOnlyList<long>> GetUserRoleIdsAsync(TenantScope tenant, long userId) =>
        HashSetUtils.Order(await dbFactory.Create().TenantQueryable<UserRoleDO>(tenant).Where(it => it.UserId == userId)
            .OrderBy(it => it.Id).Select(it => it.RoleId).ToListAsync().ConfigureAwait(false));

    /// <summary>roleIds 含 null 成员时 Java 插入 role_id 为 NULL 的行失败、整体回滚，这里不写库直接按系统异常。</summary>
    public Task AssignUserRoleAsync(TenantScope tenant, long? operatorId, PermissionAssignUserRoleReqVO request)
    {
        var roleIds = request.RoleIds ?? [];
        if (roleIds.Any(id => id is null))
        {
            throw new InvalidOperationException("roleIds 含 null 成员（Java 插入 role_id 为 NULL 失败）");
        }
        return dbFactory.InTransactionAsync(async tx =>
        {
            await AssignUserRoleAsync(tx, tenant, operatorId, request.UserId!.Value, roleIds.Select(id => id!.Value)).ConfigureAwait(false);
            return true;
        });
    }

    /// <summary>
    /// PermissionServiceImpl#assignRoleMenu：在调用方事务里按差集新增（insertBatch，补审计字段）、删除（delete(Wrapper)）。
    /// menuIds 含 null 成员（套餐 JSON 列的历史 null，TenantPackageDO.java:51）时，库里的 menu_id 不会是 NULL，所以 null 一定在新增差集里，
    /// insertBatch 写入 menu_id 为 NULL 违反 NOT NULL 约束，整个事务回滚；这里在写库前按系统异常抛出（调用方事务随之回滚，不留半截数据）。
    /// </summary>
    internal async Task AssignRoleMenuAsync(ISqlSugarClient tx, TenantScope tenant, long? operatorId, long roleId, IEnumerable<long?> menuIds)
    {
        var current = HashSetUtils.Order(await tx.TenantQueryable<RoleMenuDO>(tenant).Where(it => it.RoleId == roleId).OrderBy(it => it.Id)
            .Select(it => it.MenuId).ToListAsync().ConfigureAwait(false));
        var wantedWithNulls = HashSetUtils.OrderWithNulls(menuIds);
        if (wantedWithNulls.Contains(null))
        {
            throw new InvalidOperationException("角色菜单含 null 成员（Java 插入 menu_id 为 NULL 失败，事务回滚）");
        }
        var wanted = wantedWithNulls.Select(id => id!.Value).ToList();
        var now = clock.Now();
        foreach (var menuId in wanted.Except(current))
        {
            await tx.InsertAsync(new RoleMenuDO { RoleId = roleId, MenuId = menuId, TenantId = tenant.InsertId }, now, operatorId)
                .ConfigureAwait(false);
        }
        var removed = current.Except(wanted).ToList();
        if (removed.Count > 0)
        {
            await tx.TenantUpdateable<RoleMenuDO>(tenant).Where(it => it.RoleId == roleId && removed.Contains(it.MenuId))
                .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
        }
    }

    /// <summary>PermissionServiceImpl#assignUserRole：在调用方事务里按差集新增、删除用户的角色。</summary>
    internal async Task AssignUserRoleAsync(ISqlSugarClient tx, TenantScope tenant, long? operatorId, long userId, IEnumerable<long> roleIds)
    {
        var current = HashSetUtils.Order(await tx.TenantQueryable<UserRoleDO>(tenant).Where(it => it.UserId == userId).OrderBy(it => it.Id)
            .Select(it => it.RoleId).ToListAsync().ConfigureAwait(false));
        var wanted = HashSetUtils.Order(roleIds);
        var now = clock.Now();
        foreach (var roleId in wanted.Except(current))
        {
            await tx.InsertAsync(new UserRoleDO { UserId = userId, RoleId = roleId, TenantId = tenant.InsertId }, now, operatorId)
                .ConfigureAwait(false);
        }
        var removed = current.Except(wanted).ToList();
        if (removed.Count > 0)
        {
            await tx.TenantUpdateable<UserRoleDO>(tenant).Where(it => it.UserId == userId && removed.Contains(it.RoleId))
                .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
        }
    }
}
