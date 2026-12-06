using SqlSugar;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Permission;

/// <summary>
/// 权限判定与登录用户的角色、菜单，对应 Java PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl 中本阶段用到的部分。
/// 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存，首版每次查库。
/// </summary>
internal sealed class PermissionService(DbFactory dbFactory, PermissionRepository repository)
{
    /// <summary>PermissionServiceImpl#getUserRoleIdListByUserId。</summary>
    public async Task<List<long>> GetUserRoleIdListByUserIdAsync(TenantScope scope, long userId) =>
        (await repository.SelectUserRoleIdsAsync(dbFactory.Create(), scope, userId).ConfigureAwait(false)).Distinct().ToList();

    /// <summary>RoleServiceImpl#getRoleList(ids)。</summary>
    public Task<List<RoleDO>> GetRoleListAsync(TenantScope scope, IReadOnlyCollection<long> ids) =>
        repository.SelectRolesByIdsAsync(dbFactory.Create(), scope, ids);

    /// <summary>用户的启用角色（getEnableUserRoleListByUserIdFromCache）。</summary>
    public async Task<List<RoleDO>> GetEnableUserRoleListAsync(TenantScope scope, long userId)
    {
        var ids = await GetUserRoleIdListByUserIdAsync(scope, userId).ConfigureAwait(false);
        var roles = await GetRoleListAsync(scope, ids).ConfigureAwait(false);
        return EnableRoles(roles);
    }

    public static List<RoleDO> EnableRoles(IEnumerable<RoleDO> roles) =>
        roles.Where(role => role.Status == SystemEnums.StatusEnable).ToList();

    private static bool HasAnySuperAdmin(IEnumerable<RoleDO> roles) =>
        roles.Any(role => role.Code == SystemEnums.RoleCodeSuperAdmin);

    /// <summary>
    /// PermissionServiceImpl#hasAnyPermissions：权限为空时通过；没有启用角色时拒绝；任一权限对应的菜单授予了用户任一角色时通过；
    /// 否则看是否有超级管理员角色。不看菜单状态（与 Java 一致）。
    /// </summary>
    public async Task<bool> HasAnyPermissionsAsync(TenantScope scope, long userId, IReadOnlyList<string> permissions)
    {
        if (permissions.Count == 0)
        {
            return true;
        }
        var roles = await GetEnableUserRoleListAsync(scope, userId).ConfigureAwait(false);
        if (roles.Count == 0)
        {
            return false;
        }
        var roleIds = roles.Select(role => role.Id).ToList();
        var db = dbFactory.Create();
        foreach (var permission in permissions)
        {
            var menuIds = await repository.SelectMenuIdsByPermissionAsync(db, permission).ConfigureAwait(false);
            if (await repository.ExistsRoleMenuAsync(db, scope, roleIds, menuIds).ConfigureAwait(false))
            {
                return true;
            }
        }
        return HasAnySuperAdmin(roles);
    }

    /// <summary>PermissionServiceImpl#getRoleMenuListByRoleId：超级管理员取全部菜单，否则取角色授予的菜单。</summary>
    public async Task<List<long>> GetRoleMenuListByRoleIdAsync(TenantScope scope, IReadOnlyCollection<RoleDO> roles)
    {
        if (roles.Count == 0)
        {
            return [];
        }
        var db = dbFactory.Create();
        if (HasAnySuperAdmin(roles))
        {
            return await repository.SelectAllMenuIdsAsync(db).ConfigureAwait(false);
        }
        var ids = await repository.SelectMenuIdsByRoleIdsAsync(db, scope, roles.Select(role => role.Id).ToList()).ConfigureAwait(false);
        return ids.Distinct().ToList();
    }

    /// <summary>MenuServiceImpl#getMenuList(ids)。</summary>
    public Task<List<MenuDO>> GetMenuListAsync(IReadOnlyList<long> ids) =>
        ids.Count == 0 ? Task.FromResult(new List<MenuDO>()) : repository.SelectMenusByIdsAsync(dbFactory.Create(), ids);

    /// <summary>
    /// MenuServiceImpl#filterDisableMenus：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。
    /// </summary>
    public static List<MenuDO> FilterDisableMenus(IReadOnlyList<MenuDO> menus)
    {
        var byId = new Dictionary<long, MenuDO>();
        foreach (var menu in menus)
        {
            byId.TryAdd(menu.Id, menu);
        }
        var cache = new Dictionary<long, bool>();
        bool Disabled(MenuDO menu, int depth)
        {
            if (cache.TryGetValue(menu.Id, out var cached))
            {
                return cached;
            }
            bool result;
            if (menu.Status == SystemEnums.StatusDisable || depth > byId.Count)
            {
                result = true;
            }
            else if (menu.ParentId == SystemEnums.MenuIdRoot)
            {
                result = false;
            }
            else
            {
                result = !byId.TryGetValue(menu.ParentId, out var parent) || Disabled(parent, depth + 1);
            }
            cache[menu.Id] = result;
            return result;
        }
        return menus.Where(menu => !Disabled(menu, 0)).ToList();
    }
}

/// <summary>
/// 权限相关查询：UserRoleMapper、RoleMapper、RoleMenuMapper（带租户），MenuMapper（system_menu 没有 tenant_id 列）。
/// </summary>
internal sealed class PermissionRepository
{
    public Task<List<long>> SelectUserRoleIdsAsync(ISqlSugarClient db, TenantScope scope, long userId) =>
        db.TenantQueryable<UserRoleDO>(scope).Where(it => it.UserId == userId).OrderBy(it => it.Id).Select(it => it.RoleId).ToListAsync();

    public Task<List<RoleDO>> SelectRolesByIdsAsync(ISqlSugarClient db, TenantScope scope, IReadOnlyCollection<long> ids)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(new List<RoleDO>());
        }
        var list = ids.ToList();
        return db.TenantQueryable<RoleDO>(scope).Where(it => list.Contains(it.Id)).OrderBy(it => it.Id).ToListAsync();
    }

    public Task<List<long>> SelectMenuIdsByRoleIdsAsync(ISqlSugarClient db, TenantScope scope, List<long> roleIds)
    {
        if (roleIds.Count == 0)
        {
            return Task.FromResult(new List<long>());
        }
        return db.TenantQueryable<RoleMenuDO>(scope).Where(it => roleIds.Contains(it.RoleId)).OrderBy(it => it.Id)
            .Select(it => it.MenuId).ToListAsync();
    }

    public async Task<bool> ExistsRoleMenuAsync(ISqlSugarClient db, TenantScope scope, List<long> roleIds, List<long> menuIds)
    {
        if (roleIds.Count == 0 || menuIds.Count == 0)
        {
            return false;
        }
        var rows = await db.TenantQueryable<RoleMenuDO>(scope)
            .Where(it => roleIds.Contains(it.RoleId) && menuIds.Contains(it.MenuId))
            .Take(1).Select(it => it.Id).ToListAsync().ConfigureAwait(false);
        return rows.Count > 0;
    }

    public Task<List<long>> SelectAllMenuIdsAsync(ISqlSugarClient db) =>
        db.QueryableNoTenant<MenuDO>().OrderBy(it => it.Id).Select(it => it.Id).ToListAsync();

    public Task<List<long>> SelectMenuIdsByPermissionAsync(ISqlSugarClient db, string permission) =>
        db.QueryableNoTenant<MenuDO>().Where(it => it.Permission == permission).OrderBy(it => it.Id).Select(it => it.Id).ToListAsync();

    /// <summary>MenuMapper#selectByIds，按主键升序，每批 1000 个。</summary>
    public async Task<List<MenuDO>> SelectMenusByIdsAsync(ISqlSugarClient db, IReadOnlyList<long> ids)
    {
        var result = new List<MenuDO>();
        foreach (var batch in ids.Chunk(1000))
        {
            var list = batch.ToList();
            result.AddRange(await db.QueryableNoTenant<MenuDO>().Where(it => list.Contains(it.Id)).OrderBy(it => it.Id)
                .ToListAsync().ConfigureAwait(false));
        }
        return result;
    }
}
