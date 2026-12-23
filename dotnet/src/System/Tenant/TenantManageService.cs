using System.Data;
using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Db;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Permission.Grant;
using Yudao.Module.System.Permission.Role;
using Yudao.Module.System.User;

namespace Yudao.Module.System.Tenant;

/// <summary>
/// 租户管理，对应 Java TenantServiceImpl 的管理部分（TenantController 需要登录的接口）。system_tenant 没有 tenant_id 列，查询不加租户条件。
/// </summary>
public interface ITenantManageService
{
    /// <summary>
    /// TenantServiceImpl#createTenant：一个事务里插入租户，在新租户里创建租户管理员角色（授予套餐菜单）与管理员账号并授角色，
    /// 最后回写联系人；任一步失败整体回滚。提交后在新租户下写「创建角色」「创建用户」操作日志。
    /// </summary>
    Task<long> CreateTenantAsync(OperateLogRequest operation, TenantSaveReqVO request);

    /// <summary>TenantServiceImpl#updateTenant：只写非 null 的字段；套餐变化时同一事务里按新套餐调整该租户各角色的菜单。</summary>
    Task UpdateTenantAsync(long? operatorId, TenantSaveReqVO request);

    Task DeleteTenantAsync(long? operatorId, long id);

    /// <summary>TenantServiceImpl#deleteTenantList：按顺序校验，null 成员报「租户不存在」（selectById(null) 为 null）。</summary>
    Task DeleteTenantListAsync(long? operatorId, LongList ids);

    Task<TenantRespVO?> GetTenantAsync(long id);

    Task<PageResult<TenantRespVO>> GetTenantPageAsync(TenantPageReqVO request);
}

/// <summary>租户套餐，对应 Java TenantPackageServiceImpl。system_tenant_package 没有 tenant_id 列。</summary>
public interface ITenantPackageService
{
    Task<long> CreateTenantPackageAsync(long? operatorId, TenantPackageSaveReqVO request);

    /// <summary>
    /// TenantPackageServiceImpl#updateTenantPackage：菜单（按 Java HashSet 的遍历顺序逐个比较，CollUtil.isEqualList）变化时，同一事务里
    /// 调整使用该套餐的每个租户的角色菜单。
    /// </summary>
    Task UpdateTenantPackageAsync(long? operatorId, TenantPackageSaveReqVO request);

    Task DeleteTenantPackageAsync(long? operatorId, long id);

    /// <summary>TenantPackageServiceImpl#deleteTenantPackageList：只校验是否有租户在用，不校验是否存在。</summary>
    Task DeleteTenantPackageListAsync(long? operatorId, LongList ids);

    Task<TenantPackageRespVO?> GetTenantPackageAsync(long id);

    Task<PageResult<TenantPackageRespVO>> GetTenantPackagePageAsync(TenantPackagePageReqVO request);

    /// <summary>开启的套餐（TenantPackageController#getTenantPackageList）。</summary>
    Task<IReadOnlyList<TenantPackageSimpleRespVO>> GetTenantPackageSimpleListAsync();
}

/// <summary>
/// <see cref="ITenantManageService"/> 与 <see cref="ITenantPackageService"/> 的实现。查重时库里已有多行按系统异常（Java selectOne）。
/// 一致性（.NET 增强，与 Go 参照一致；Java 默认隔离级别且不加锁）：
/// <list type="bullet">
/// <item>套餐改菜单：READ COMMITTED，先锁套餐行（FOR UPDATE），再按 package_id 枚举租户并传播。</item>
/// <item>租户修改：READ COMMITTED，先锁租户行（FOR UPDATE），再按编号升序对原套餐、新套餐行加共享锁。</item>
/// <item>创建租户：READ COMMITTED，等锁后读取最新套餐状态，避免 OceanBase 旧快照冲突。对套餐行加共享锁；角色菜单分配（PermissionAssignService）对租户行、套餐行加共享锁。</item>
/// </list>
/// 并发的一方先提交时，另一方等锁后读到其已提交的授权、租户或菜单，最终角色菜单与租户所属套餐一致。
/// </summary>
internal sealed class TenantManageService(
    DbFactory dbFactory,
    RoleService roleService,
    PermissionAssignService permissionAssignService,
    UserService userService,
    OperateLogDispatcher operateLogs,
    AppClock clock) : ITenantManageService, ITenantPackageService
{
    private const string TenantAdminRoleRemark = "系统自动生成";

    private static readonly DataPermissionScope CreateIgnore =
        DataPermissionScope.Ignore("TenantServiceImpl#createTenant @DataPermission(enable = false)");

    // ---------- 租户 ----------

    public async Task<long> CreateTenantAsync(OperateLogRequest operation, TenantSaveReqVO request)
    {
        var operatorId = operation.UserId;
        var (tenantId, records) = await dbFactory.InTransactionAsync(async tx =>
        {
            await ValidTenantNameDuplicateAsync(tx, request.Name!, null).ConfigureAwait(false);
            await ValidTenantWebsiteDuplicateAsync(tx, request.Websites, null).ConfigureAwait(false);
            var package = await ValidTenantPackageAsync(tx, request.PackageId!.Value).ConfigureAwait(false);
            var now = clock.Now();
            var row = new TenantDO
            {
                Id = request.Id ?? 0,
                Name = request.Name!,
                ContactName = request.ContactName!,
                ContactMobile = request.ContactMobile,
                Status = request.Status!.Value,
                Websites = request.Websites is { } websites ? TenantWebsites.Format(websites) : null,
                PackageId = request.PackageId.Value,
                ExpireTime = DbFactory.RoundToMicroseconds(request.ExpireTime!.Value),
                AccountCount = request.AccountCount!.Value,
            };
            var id = await tx.InsertAsync(row, now, operatorId, request.Id).ConfigureAwait(false);

            // TenantUtils.execute(新租户)：创建租户管理员角色并授予套餐菜单，再创建管理员账号（TenantConvert#convert02）并授角色
            var scope = TenantScope.Of(id);
            var (roleId, roleRecord) = await roleService.CreateRoleAsync(tx, scope, operatorId, new RoleSaveReqVO
            {
                Name = RoleCode.TenantAdminName,
                Code = RoleCode.TenantAdmin,
                Sort = 0,
                Remark = TenantAdminRoleRemark,
            }, RoleType.System).ConfigureAwait(false);
            await permissionAssignService.AssignRoleMenuAsync(tx, scope, operatorId, roleId, MenuIdsOf(package)).ConfigureAwait(false);
            var (userId, userRecord) = await userService.CreateUserAsync(tx, scope, CreateIgnore, operatorId, new UserSaveReqVO
            {
                Username = request.Username,
                Password = request.Password,
                Nickname = request.ContactName,
                Mobile = request.ContactMobile,
            }).ConfigureAwait(false);
            await permissionAssignService.AssignUserRoleAsync(tx, scope, operatorId, userId, [roleId]).ConfigureAwait(false);
            await tx.UpdateableNoTenant<TenantDO>().SetColumns(it => it.ContactUserId == userId).UpdateFill(now, operatorId)
                .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            OperateLogRecord[] logs = userRecord is null ? [roleRecord] : [roleRecord, userRecord];
            return (id, logs);
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
        await operateLogs.DispatchAsync(tenantId, operation, records).ConfigureAwait(false);
        return tenantId;
    }

    public Task UpdateTenantAsync(long? operatorId, TenantSaveReqVO request) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            var old = await ValidateUpdateTenantAsync(tx, request.Id, lockRow: true).ConfigureAwait(false);
            await ValidTenantNameDuplicateAsync(tx, request.Name!, request.Id).ConfigureAwait(false);
            await ValidTenantWebsiteDuplicateAsync(tx, request.Websites, request.Id).ConfigureAwait(false);
            var packageId = request.PackageId!.Value;
            var package = await LockPackagesForUpdateAsync(tx, old.PackageId, packageId).ConfigureAwait(false);

            var name = request.Name!;
            var contactName = request.ContactName!;
            var status = request.Status!.Value;
            var expireTime = DbFactory.RoundToMicroseconds(request.ExpireTime!.Value);
            var accountCount = request.AccountCount!.Value;
            var update = tx.UpdateableNoTenant<TenantDO>()
                .SetColumns(it => it.Name == name)
                .SetColumns(it => it.ContactName == contactName)
                .SetColumns(it => it.Status == status)
                .SetColumns(it => it.PackageId == packageId)
                .SetColumns(it => it.ExpireTime == expireTime)
                .SetColumns(it => it.AccountCount == accountCount);
            if (request.ContactMobile is { } contactMobile)
            {
                update = update.SetColumns(it => it.ContactMobile == contactMobile);
            }
            if (request.Websites is { } websites)
            {
                var text = TenantWebsites.Format(websites);
                update = update.SetColumns(it => it.Websites == text);
            }
            var oldId = old.Id;
            await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == oldId).ExecuteCommandAsync().ConfigureAwait(false);
            if (old.PackageId != packageId)
            {
                await UpdateTenantRoleMenuAsync(tx, operatorId, old.Id, MenuIdsOf(package)).ConfigureAwait(false);
            }
            return true;
        }, IsolationLevel.ReadCommitted);

    public async Task DeleteTenantAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateUpdateTenantAsync(db, id, lockRow: false).ConfigureAwait(false);
        await db.UpdateableNoTenant<TenantDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteTenantListAsync(long? operatorId, LongList ids)
    {
        var db = dbFactory.Create();
        foreach (var id in ids.BeforeNull)
        {
            await ValidateUpdateTenantAsync(db, id, lockRow: false).ConfigureAwait(false);
        }
        if (ids.HasNull)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantNotExists);
        }
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await db.UpdateableNoTenant<TenantDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<TenantRespVO?> GetTenantAsync(long id)
    {
        var row = await FirstAsync(dbFactory.Create().QueryableNoTenant<TenantDO>().Where(it => it.Id == id)).ConfigureAwait(false);
        return row is null ? null : TenantRespVO.Of(row);
    }

    /// <summary>TenantMapper#selectPage：likeIfPresent(name、contactName、contactMobile)、eqIfPresent(status)、betweenIfPresent(createTime)，按 id 倒序。</summary>
    public async Task<PageResult<TenantRespVO>> GetTenantPageAsync(TenantPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<TenantDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(StringUtils.HasText(request.ContactName), it => it.ContactName.Contains(request.ContactName!))
                .WhereIF(StringUtils.HasText(request.ContactMobile), it => it.ContactMobile!.Contains(request.ContactMobile!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(TenantRespVO.Of);
    }

    /// <summary>
    /// TenantServiceImpl#updateTenantRoleMenu：在调用方事务里，租户管理员角色的菜单改为套餐菜单，其它角色取与套餐菜单的交集
    /// （角色是超级管理员时以全部菜单求交集，与 getRoleMenuListByRoleId 一致）。
    /// </summary>
    private async Task UpdateTenantRoleMenuAsync(ISqlSugarClient tx, long? operatorId, long tenantId, List<long?> menuIds)
    {
        var scope = TenantScope.Of(tenantId);
        var roles = await tx.TenantQueryable<RoleDO>(scope).OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        if (roles.Any(role => role.TenantId != tenantId))
        {
            throw new InvalidOperationException($"角色租户不匹配（TenantServiceImpl#updateTenantRoleMenu Assert），租户 {tenantId}");
        }
        // 其它角色取与套餐菜单的交集（CollUtil.intersectionDistinct）：角色菜单里没有 null，交集不含 null；
        // 租户管理员角色直接分配套餐菜单，含 null 时 AssignRoleMenuAsync 按系统异常整体回滚
        var allowed = menuIds.ToHashSet();
        foreach (var role in roles)
        {
            if (role.Code == RoleCode.TenantAdmin)
            {
                await permissionAssignService.AssignRoleMenuAsync(tx, scope, operatorId, role.Id, menuIds).ConfigureAwait(false);
                continue;
            }
            var current = await PermissionAssignService.RoleMenuIdsAsync(tx, scope, role.Id).ConfigureAwait(false);
            var kept = current.Where(id => allowed.Contains(id)).Distinct().Select(id => (long?)id).ToList();
            await permissionAssignService.AssignRoleMenuAsync(tx, scope, operatorId, role.Id, kept).ConfigureAwait(false);
        }
    }

    /// <summary>TenantServiceImpl#validateUpdateTenant：存在（id 为 null 时同样不存在）且不是系统租户；lockRow 时（事务里）对租户行加写锁。</summary>
    private static async Task<TenantDO> ValidateUpdateTenantAsync(ISqlSugarClient db, long? id, bool lockRow)
    {
        TenantDO? tenant = null;
        if (id is { } value)
        {
            var query = db.QueryableNoTenant<TenantDO>().Where(it => it.Id == value).Take(1);
            var rows = lockRow ? await query.ToListForUpdateAsync(db).ConfigureAwait(false) : await query.ToListAsync().ConfigureAwait(false);
            tenant = rows.FirstOrDefault();
        }
        if (tenant is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantNotExists);
        }
        if (tenant.PackageId == TenantPackageDO.PackageIdSystem)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantCanNotUpdateSystem);
        }
        return tenant;
    }

    private static async Task ValidTenantNameDuplicateAsync(ISqlSugarClient db, string name, long? id)
    {
        var found = await SelectOneAsync(db.QueryableNoTenant<TenantDO>().Where(it => it.Name == name), "租户名")
            .ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantNameDuplicate, name);
        }
    }

    /// <summary>TenantServiceImpl#validTenantWebsiteDuplicate：逐个域名按 FIND_IN_SET 查找（null 成员匹配不到），排除自己后仍有则重复。</summary>
    private static async Task ValidTenantWebsiteDuplicateAsync(ISqlSugarClient db, IReadOnlyList<string?>? websites, long? excludeId)
    {
        foreach (var website in websites ?? [])
        {
            if (website is null)
            {
                continue;
            }
            var rows = await db.QueryableNoTenant<TenantDO>().Where(db.FindInSet("@website", "websites"), new { website })
                .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
            if (rows.Any(row => excludeId is null || row.Id != excludeId))
            {
                throw ServiceException.Of(ErrorCodeConstants.TenantWebsiteDuplicate, website);
            }
        }
    }

    /// <summary>
    /// TenantPackageServiceImpl#validTenantPackage：存在且开启。在调用方事务里对套餐行加共享锁，与套餐改菜单串行。
    /// </summary>
    private static async Task<TenantPackageDO> ValidTenantPackageAsync(ISqlSugarClient tx, long id)
    {
        var rows = await tx.QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == id).Take(1).ToListForShareAsync(tx).ConfigureAwait(false);
        var package = rows.FirstOrDefault() ?? throw ServiceException.Of(ErrorCodeConstants.TenantPackageNotExists);
        if (package.Status == CommonStatus.Disable)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantPackageDisable, package.Name);
        }
        return package;
    }

    /// <summary>
    /// 租户修改时的套餐锁：校验并共享锁新套餐；套餐变化时原套餐也加共享锁（只用于互斥，不校验状态，允许从禁用的套餐迁出），
    /// 两行按编号升序加锁，避免与另一方向的换套餐死锁。
    /// </summary>
    private static async Task<TenantPackageDO> LockPackagesForUpdateAsync(ISqlSugarClient tx, long oldId, long newId)
    {
        async Task LockOldAsync() =>
            await tx.QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == oldId).Take(1).ToListForShareAsync(tx).ConfigureAwait(false);

        if (oldId < newId)
        {
            await LockOldAsync().ConfigureAwait(false);
        }
        var package = await ValidTenantPackageAsync(tx, newId).ConfigureAwait(false);
        if (oldId > newId)
        {
            await LockOldAsync().ConfigureAwait(false);
        }
        return package;
    }

    // ---------- 租户套餐 ----------

    public async Task<long> CreateTenantPackageAsync(long? operatorId, TenantPackageSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidatePackageNameUniqueAsync(db, null, request.Name).ConfigureAwait(false);
        var menuIds = RequestMenuIds(request);
        var row = new TenantPackageDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Status = request.Status!.Value,
            Remark = request.Remark,
            MenuIds = JsonLongSet.FormatWithNulls(menuIds),
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public Task UpdateTenantPackageAsync(long? operatorId, TenantPackageSaveReqVO request) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            if (request.Id is not { } id)
            {
                throw ServiceException.Of(ErrorCodeConstants.TenantPackageNotExists);
            }
            var old = (await tx.QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == id).Take(1).ToListForUpdateAsync(tx).ConfigureAwait(false))
                .FirstOrDefault() ?? throw ServiceException.Of(ErrorCodeConstants.TenantPackageNotExists);
            await ValidatePackageNameUniqueAsync(tx, id, request.Name).ConfigureAwait(false);
            var menuIds = RequestMenuIds(request);
            var name = request.Name!;
            var status = request.Status!.Value;
            var text = JsonLongSet.FormatWithNulls(menuIds);
            var update = tx.UpdateableNoTenant<TenantPackageDO>()
                .SetColumns(it => it.Name == name)
                .SetColumns(it => it.Status == status)
                .SetColumns(it => it.MenuIds == text);
            if (request.Remark is { } remark)
            {
                update = update.SetColumns(it => it.Remark == remark);
            }
            await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            // CollUtil.isEqualList：库里的菜单为 null（空白文本）与非 null 不相等；都非 null 时按 HashSet 遍历顺序逐个比较
            // （null 成员参与比较：历史数据含 null、新菜单不含时不相等，照 Java 重新同步各租户角色；新菜单含 null 时同样参与顺序比较）
            var oldMenuIds = JsonLongSet.ParseWithNulls(old.MenuIds) is { } parsed ? HashSetUtils.OrderWithNulls(parsed) : null;
            if (oldMenuIds is not null && oldMenuIds.SequenceEqual(menuIds))
            {
                return true;
            }
            var tenantIds = await tx.QueryableNoTenant<TenantDO>().Where(it => it.PackageId == id).OrderBy(it => it.Id)
                .Select(it => it.Id).ToListAsync().ConfigureAwait(false);
            foreach (var tenantId in tenantIds)
            {
                await UpdateTenantRoleMenuAsync(tx, operatorId, tenantId, menuIds).ConfigureAwait(false);
            }
            return true;
        }, IsolationLevel.ReadCommitted);

    /// <summary>
    /// TenantPackageServiceImpl#deleteTenantPackage：存在 → 没有租户在用 → 删除。Java 不加锁；这里在 READ COMMITTED 事务里先对套餐行加写锁
    /// （建租户、改租户对套餐行加共享锁），锁住后再查使用情况、只删锁住的行：并发建租户或换套餐要么先提交、删除时看到在用而失败，
    /// 要么等删除提交后读不到套餐而失败，不会留下指向已删除套餐的租户。
    /// </summary>
    public Task DeleteTenantPackageAsync(long? operatorId, long id) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            _ = (await tx.QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == id).Take(1).ToListForUpdateAsync(tx).ConfigureAwait(false))
                .FirstOrDefault() ?? throw ServiceException.Of(ErrorCodeConstants.TenantPackageNotExists);
            await ValidateTenantUsedAsync(tx, id).ConfigureAwait(false);
            await tx.UpdateableNoTenant<TenantPackageDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
            return true;
        }, IsolationLevel.ReadCommitted);

    /// <summary>
    /// TenantPackageServiceImpl#deleteTenantPackageList：逐个校验没有租户在用 → 批量删除。加锁同单个删除：先按编号升序对存在的套餐行加写锁，
    /// 再按请求顺序校验，只删锁住的行。
    /// </summary>
    public Task DeleteTenantPackageListAsync(long? operatorId, LongList ids) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            var list = ids.Values.Distinct().Order().ToList();
            List<long> locked = list.Count == 0
                ? []
                : (await tx.QueryableNoTenant<TenantPackageDO>().Where(it => list.Contains(it.Id)).OrderBy(it => it.Id).ToListForUpdateAsync(tx)
                    .ConfigureAwait(false)).Select(it => it.Id).ToList();
            // null 成员：selectCountByPackageId(null) 生成 package_id = NULL，计数为 0
            foreach (var id in ids.Values)
            {
                await ValidateTenantUsedAsync(tx, id).ConfigureAwait(false);
            }
            if (locked.Count > 0)
            {
                await tx.UpdateableNoTenant<TenantPackageDO>().Where(it => locked.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
                    .ConfigureAwait(false);
            }
            return true;
        }, IsolationLevel.ReadCommitted);

    public async Task<TenantPackageRespVO?> GetTenantPackageAsync(long id)
    {
        var row = await FirstAsync(dbFactory.Create().QueryableNoTenant<TenantPackageDO>().Where(it => it.Id == id)).ConfigureAwait(false);
        return row is null ? null : TenantPackageRespVO.Of(row);
    }

    /// <summary>TenantPackageMapper#selectPage：likeIfPresent(name、remark)、eqIfPresent(status)、betweenIfPresent(createTime)，按 id 倒序。</summary>
    public async Task<PageResult<TenantPackageRespVO>> GetTenantPackagePageAsync(TenantPackagePageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<TenantPackageDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(StringUtils.HasText(request.Remark), it => it.Remark!.Contains(request.Remark!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(TenantPackageRespVO.Of);
    }

    public async Task<IReadOnlyList<TenantPackageSimpleRespVO>> GetTenantPackageSimpleListAsync()
    {
        var rows = await dbFactory.Create().QueryableNoTenant<TenantPackageDO>().Where(it => it.Status == CommonStatus.Enable)
            .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        return rows.Select(TenantPackageSimpleRespVO.Of).ToList();
    }

    /// <summary>TenantPackageServiceImpl#validateTenantPackageNameUnique：StrUtil.isBlank 时跳过；多于一行按系统异常。</summary>
    private static async Task ValidatePackageNameUniqueAsync(ISqlSugarClient db, long? id, string? name)
    {
        if (StringUtils.IsBlank(name))
        {
            return;
        }
        var found = await SelectOneAsync(db.QueryableNoTenant<TenantPackageDO>().Where(it => it.Name == name), "套餐名")
            .ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantPackageNameDuplicate);
        }
    }

    private static async Task ValidateTenantUsedAsync(ISqlSugarClient db, long packageId)
    {
        if (await db.QueryableNoTenant<TenantDO>().Where(it => it.PackageId == packageId).CountAsync().ConfigureAwait(false) > 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantPackageUsed);
        }
    }

    /// <summary>
    /// 请求里的菜单编号，按 Java HashSet 的遍历顺序。null 成员照 Java 保留：JacksonTypeHandler 把 null 原样存进 JSON 列（如 <c>[1,null]</c>，
    /// TenantPackageDO.java:51），之后给租户管理员角色授权时才因 menu_id 为 NULL 失败。
    /// </summary>
    private static List<long?> RequestMenuIds(TenantPackageSaveReqVO request) => HashSetUtils.OrderWithNulls(request.MenuIds!);

    /// <summary>套餐的菜单（JacksonTypeHandler 读成 HashSet，历史 null 成员保留；列为空白时 Java 为 null，assignRoleMenu 按空集合处理）。</summary>
    private static List<long?> MenuIdsOf(TenantPackageDO package) =>
        JsonLongSet.ParseWithNulls(package.MenuIds) is { } ids ? HashSetUtils.OrderWithNulls(ids) : [];

    private static async Task<T?> FirstAsync<T>(ISugarQueryable<T> query) where T : class
    {
        var rows = await query.OrderBy("id").Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>
    /// BaseMapperX#selectOne：多于一行时 MyBatis 抛 TooManyResultsException，按系统异常（原表没有名称唯一索引，历史数据可能同名）。
    /// </summary>
    private static async Task<T?> SelectOneAsync<T>(ISugarQueryable<T> query, string what) where T : class
    {
        var rows = await query.OrderBy("id").Take(2).ToListAsync().ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException(what + " 对应多行（selectOne 期望一行）"),
        };
    }
}
