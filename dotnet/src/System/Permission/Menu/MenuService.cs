using System.Linq.Expressions;
using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Permission.Menu;

/// <summary>
/// 菜单服务，对应 Java MenuServiceImpl。system_menu 没有 tenant_id 列；删除菜单时只清理当前租户的角色菜单授权
/// （RoleMenuMapper#deleteListByMenuId 经租户插件加租户条件）。Java 的 permission_menu_ids 缓存这里不存在，不需要清理。
/// </summary>
public interface IMenuService
{
    Task<long> CreateMenuAsync(long? operatorId, MenuSaveVO request);

    Task UpdateMenuAsync(long? operatorId, MenuSaveVO request);

    Task DeleteMenuAsync(TenantScope tenant, long? operatorId, long id);

    /// <summary>
    /// MenuServiceImpl#deleteMenuList：逐个检查子菜单后批量删除。ids 含 null 时 Java 在 processMenuDeleted(null) 的
    /// @CacheEvict 上因缓存键为 null 抛异常，整体回滚，这里按系统异常。
    /// </summary>
    Task DeleteMenuListAsync(TenantScope tenant, long? operatorId, LongList ids);

    /// <summary>MenuServiceImpl#getMenuListByTenant 后按 sort 稳定排序（MenuController#getMenuList）。</summary>
    Task<IReadOnlyList<MenuRespVO>> GetMenuListAsync(TenantScope tenant, LoginUser? loginUser, MenuListReqVO request);

    /// <summary>开启的菜单，去掉父链上有禁用或缺失的，按 sort 稳定排序（MenuController#getSimpleMenuList）。</summary>
    Task<IReadOnlyList<MenuSimpleRespVO>> GetSimpleMenuListAsync(TenantScope tenant, LoginUser? loginUser);

    Task<MenuRespVO?> GetMenuAsync(long id);
}

/// <summary>
/// <see cref="IMenuService"/> 的实现。
/// </summary>
internal sealed class MenuService(DbFactory dbFactory, PermissionService permissionService, AppClock clock) : IMenuService
{
    public async Task<long> CreateMenuAsync(long? operatorId, MenuSaveVO request)
    {
        var db = dbFactory.Create();
        await ValidateParentMenuAsync(db, request.ParentId!.Value, null).ConfigureAwait(false);
        await ValidateMenuNameAsync(db, request.ParentId!.Value, request.Name!, null).ConfigureAwait(false);
        await ValidateMenuComponentNameAsync(db, request.ComponentName, null).ConfigureAwait(false);
        InitMenuProperty(request);
        var row = new MenuDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Permission = request.Permission,
            Type = request.Type!.Value,
            Sort = request.Sort!.Value,
            ParentId = request.ParentId!.Value,
            Path = request.Path,
            Icon = request.Icon,
            Component = request.Component,
            ComponentName = request.ComponentName,
            Status = request.Status!.Value,
            Visible = request.Visible,
            KeepAlive = request.KeepAlive,
            AlwaysShow = request.AlwaysShow,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateMenuAsync(long? operatorId, MenuSaveVO request)
    {
        var db = dbFactory.Create();
        // selectById(null) 查不到：id 为 null 时同样是「菜单不存在」
        if (request.Id is not { } id || await SelectFirstAsync(db, it => it.Id == id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.MenuNotExists);
        }
        await ValidateParentMenuAsync(db, request.ParentId!.Value, id).ConfigureAwait(false);
        await ValidateMenuNameAsync(db, request.ParentId!.Value, request.Name!, id).ConfigureAwait(false);
        await ValidateMenuComponentNameAsync(db, request.ComponentName, id).ConfigureAwait(false);
        InitMenuProperty(request);

        var name = request.Name!;
        var type = request.Type!.Value;
        var sort = request.Sort!.Value;
        var parentId = request.ParentId!.Value;
        var status = request.Status!.Value;
        var update = db.UpdateableNoTenant<MenuDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Type == type)
            .SetColumns(it => it.Sort == sort)
            .SetColumns(it => it.ParentId == parentId)
            .SetColumns(it => it.Status == status);
        // updateById 只写非 null 的字段
        if (request.Permission is { } permission)
        {
            update = update.SetColumns(it => it.Permission == permission);
        }
        if (request.Path is { } path)
        {
            update = update.SetColumns(it => it.Path == path);
        }
        if (request.Icon is { } icon)
        {
            update = update.SetColumns(it => it.Icon == icon);
        }
        if (request.Component is { } component)
        {
            update = update.SetColumns(it => it.Component == component);
        }
        if (request.ComponentName is { } componentName)
        {
            update = update.SetColumns(it => it.ComponentName == componentName);
        }
        if (request.Visible is { } visible)
        {
            update = update.SetColumns(it => it.Visible == visible);
        }
        if (request.KeepAlive is { } keepAlive)
        {
            update = update.SetColumns(it => it.KeepAlive == keepAlive);
        }
        if (request.AlwaysShow is { } alwaysShow)
        {
            update = update.SetColumns(it => it.AlwaysShow == alwaysShow);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public Task DeleteMenuAsync(TenantScope tenant, long? operatorId, long id) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            // 先看子菜单再看是否存在（与 Java 的顺序一致）
            if (await CountChildrenAsync(tx, id).ConfigureAwait(false) > 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.MenuExistsChildren);
            }
            if (await SelectFirstAsync(tx, it => it.Id == id).ConfigureAwait(false) is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.MenuNotExists);
            }
            await tx.UpdateableNoTenant<MenuDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
            await ProcessMenuDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            return true;
        });

    public Task DeleteMenuListAsync(TenantScope tenant, long? operatorId, LongList ids) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            var list = ids.Values.ToList();
            foreach (var id in list)
            {
                if (await CountChildrenAsync(tx, id).ConfigureAwait(false) > 0)
                {
                    throw ServiceException.Of(ErrorCodeConstants.MenuExistsChildren);
                }
            }
            if (ids.HasNull)
            {
                throw new InvalidOperationException("批量删除菜单的编号含 null（Java 清理缓存时键为 null，整体回滚）");
            }
            if (list.Count > 0)
            {
                await tx.UpdateableNoTenant<MenuDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
                    .ConfigureAwait(false);
            }
            foreach (var id in list)
            {
                await ProcessMenuDeletedAsync(tx, tenant, id).ConfigureAwait(false);
            }
            return true;
        });

    public async Task<IReadOnlyList<MenuRespVO>> GetMenuListAsync(TenantScope tenant, LoginUser? loginUser, MenuListReqVO request)
    {
        var menus = await GetMenuListByTenantAsync(tenant, loginUser, request.Name, request.Status).ConfigureAwait(false);
        return menus.OrderBy(menu => menu.Sort).Select(MenuRespVO.Of).ToList();
    }

    public async Task<IReadOnlyList<MenuSimpleRespVO>> GetSimpleMenuListAsync(TenantScope tenant, LoginUser? loginUser)
    {
        var menus = await GetMenuListByTenantAsync(tenant, loginUser, null, CommonStatus.Enable).ConfigureAwait(false);
        return PermissionService.FilterDisableMenus(menus).OrderBy(menu => menu.Sort).Select(MenuSimpleRespVO.Of).ToList();
    }

    public async Task<MenuRespVO?> GetMenuAsync(long id)
    {
        var row = await SelectFirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : MenuRespVO.Of(row);
    }

    /// <summary>
    /// MenuServiceImpl#getMenuListByTenant：登录用户在自己的租户里是超级管理员时返回全部；否则只保留当前租户（含切换后的访问租户）
    /// 套餐里的菜单（TenantServiceImpl#handleTenantMenu：系统租户为全部菜单）。
    /// </summary>
    private async Task<List<MenuDO>> GetMenuListByTenantAsync(TenantScope tenant, LoginUser? loginUser, string? name, int? status)
    {
        var db = dbFactory.Create();
        var menus = await db.QueryableNoTenant<MenuDO>()
            .WhereIF(StringUtils.HasText(name), it => it.Name.Contains(name!))
            .WhereIF(status is not null, it => it.Status == status)
            .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        if (loginUser is not null && await permissionService.HasAnyRolesAsync(TenantScope.Of(loginUser.TenantId), loginUser.Id,
                RoleCode.SuperAdmin).ConfigureAwait(false))
        {
            return menus;
        }
        var allowed = await TenantMenuIdsAsync(db, tenant).ConfigureAwait(false);
        return menus.Where(menu => allowed.Contains(menu.Id)).ToList();
    }

    /// <summary>
    /// 当前租户可用的菜单：系统租户（套餐编号 0）为全部菜单，其它为套餐的菜单。没有租户上下文、租户或套餐不存在时 Java 是 NPE，
    /// 这里按系统异常。lockShared 时（须在事务里）对租户行、套餐行加共享锁，与租户换套餐、套餐改菜单的写锁串行。
    /// </summary>
    internal static async Task<HashSet<long?>> TenantMenuIdsAsync(ISqlSugarClient db, TenantScope tenant, bool lockShared = false)
    {
        if (tenant.IsIgnore)
        {
            throw new InvalidOperationException("没有租户上下文（TenantContextHolder.getRequiredTenantId）");
        }
        var tenantId = tenant.Id;
        var tenantQuery = db.QueryableNoTenant<TenantDO>().Where(it => it.Id == tenantId).Take(1);
        var tenantRow = (lockShared
                ? await tenantQuery.ToListForShareAsync(db).ConfigureAwait(false)
                : await tenantQuery.ToListAsync().ConfigureAwait(false))
            .FirstOrDefault() ?? throw new InvalidOperationException($"租户 {tenantId} 不存在");
        if (tenantRow.PackageId == TenantPackageDO.PackageIdSystem)
        {
            return [.. (await db.QueryableNoTenant<MenuDO>().Select(it => it.Id).ToListAsync().ConfigureAwait(false)).Select(id => (long?)id)];
        }
        var packageId = tenantRow.PackageId;
        var packageQuery = db.QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == packageId).Take(1);
        var package = (lockShared
                ? await packageQuery.ToListForShareAsync(db).ConfigureAwait(false)
                : await packageQuery.ToListAsync().ConfigureAwait(false))
            .FirstOrDefault() ?? throw new InvalidOperationException($"租户套餐 {packageId} 不存在");
        // 套餐菜单里的历史 null 成员保留：CollUtil.contains(menuIds, null) 为 true，请求里的 null 会通过 removeIf（PermissionController:46）
        return [.. JsonLongSet.ParseWithNulls(package.MenuIds) ?? []];
    }

    /// <summary>PermissionServiceImpl#processMenuDeleted：删除当前租户里该菜单的角色授权（delete(Wrapper)，不补更新人）。</summary>
    private static Task<int> ProcessMenuDeletedAsync(ISqlSugarClient tx, TenantScope tenant, long menuId) =>
        tx.TenantUpdateable<RoleMenuDO>(tenant).Where(it => it.MenuId == menuId).MarkDeletedWithoutFillAsync();

    private static Task<int> CountChildrenAsync(ISqlSugarClient db, long parentId) =>
        db.QueryableNoTenant<MenuDO>().Where(it => it.ParentId == parentId).CountAsync();

    /// <summary>按条件取第一行（按主键、父菜单主键等唯一键查询；按名称、组件名查重走 <see cref="SelectOneQueries"/>）。</summary>
    private static async Task<MenuDO?> SelectFirstAsync(ISqlSugarClient db, Expression<Func<MenuDO, bool>> where)
    {
        var rows = await db.QueryableNoTenant<MenuDO>().Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>MenuServiceImpl#validateParentMenu：根节点跳过；不能以自己为父；父菜单存在且是目录或菜单。</summary>
    private static async Task ValidateParentMenuAsync(ISqlSugarClient db, long parentId, long? childId)
    {
        if (parentId == MenuDO.IdRoot)
        {
            return;
        }
        if (parentId == childId)
        {
            throw ServiceException.Of(ErrorCodeConstants.MenuParentError);
        }
        var parent = await SelectFirstAsync(db, it => it.Id == parentId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.MenuParentNotExists);
        if (parent.Type != MenuType.Dir && parent.Type != MenuType.Menu)
        {
            throw ServiceException.Of(ErrorCodeConstants.MenuParentNotDirOrMenu);
        }
    }

    private static async Task ValidateMenuNameAsync(ISqlSugarClient db, long parentId, string name, long? id)
    {
        // MenuMapper#selectByParentIdAndName：selectOne，多行按系统异常
        var menu = await db.QueryableNoTenant<MenuDO>().Where(it => it.ParentId == parentId && it.Name == name).OrderBy(it => it.Id)
            .SelectOneAsync("菜单 parentId + name").ConfigureAwait(false);
        if (menu is not null && (id is null || menu.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.MenuNameDuplicate);
        }
    }

    /// <summary>MenuServiceImpl#validateMenuComponentName：组件名为空白（StrUtil.isBlank）时跳过。</summary>
    private static async Task ValidateMenuComponentNameAsync(ISqlSugarClient db, string? componentName, long? id)
    {
        if (StringUtils.IsBlank(componentName))
        {
            return;
        }
        // MenuMapper#selectByComponentName：selectOne，多行按系统异常
        var menu = await db.QueryableNoTenant<MenuDO>().Where(it => it.ComponentName == componentName).OrderBy(it => it.Id)
            .SelectOneAsync("菜单 componentName").ConfigureAwait(false);
        if (menu is not null && (id is null || menu.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.MenuComponentNameDuplicate);
        }
    }

    /// <summary>MenuServiceImpl#initMenuProperty：按钮的组件、组件名、图标、路由地址置空串。</summary>
    private static void InitMenuProperty(MenuSaveVO request)
    {
        if (request.Type == MenuType.Button)
        {
            request.Component = "";
            request.ComponentName = "";
            request.Icon = "";
            request.Path = "";
        }
    }
}
