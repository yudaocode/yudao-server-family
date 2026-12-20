using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Tenant;

/// <summary>
/// 租户服务，对应 Java TenantServiceImpl。登录前的三个查询与框架的租户校验。
/// </summary>
public interface ITenantService
{
    /// <summary>TenantServiceImpl#getTenantByName：只看未删除的租户，不看状态与过期时间；同名多行按系统异常。</summary>
    Task<TenantRespVO?> GetTenantByNameAsync(string name, CancellationToken cancellationToken);

    /// <summary>TenantServiceImpl#getTenantListByStatus。</summary>
    Task<IReadOnlyList<TenantRespVO>> GetTenantListByStatusAsync(int status, CancellationToken cancellationToken);

    /// <summary>TenantController#getTenantByWebsite：取第一个匹配的租户；不存在或已禁用时返回 null。</summary>
    Task<TenantRespVO?> GetEnabledTenantByWebsiteAsync(string website, CancellationToken cancellationToken);
}

/// <summary>
/// <see cref="ITenantService"/> 的实现，同时提供框架的租户校验。
/// system_tenant 是 Java @TenantIgnore 的表（没有 tenant_id 列）。
/// 与 Java 的差异：Java TenantFrameworkServiceImpl 缓存校验结果 1 分钟，这里每次查库，状态变更立即生效。
/// </summary>
internal sealed class TenantService(DbFactory dbFactory, TenantRepository repository, AppClock clock) : ITenantService
{
    public async Task<TenantRespVO?> GetTenantByNameAsync(string name, CancellationToken cancellationToken)
    {
        var rows = await repository.SelectByNameAsync(dbFactory.Create(), name).ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => TenantRespVO.Simple(rows[0]),
            _ => throw new InvalidOperationException("租户名对应多条记录"),
        };
    }

    public async Task<IReadOnlyList<TenantRespVO>> GetTenantListByStatusAsync(int status, CancellationToken cancellationToken)
    {
        var rows = await repository.SelectListByStatusAsync(dbFactory.Create(), status).ConfigureAwait(false);
        return rows.Select(TenantRespVO.Simple).ToList();
    }

    public async Task<TenantRespVO?> GetEnabledTenantByWebsiteAsync(string website, CancellationToken cancellationToken)
    {
        var rows = await repository.SelectListByWebsiteAsync(dbFactory.Create(), website).ConfigureAwait(false);
        var tenant = rows.FirstOrDefault();
        return tenant is null || tenant.Status == CommonStatus.Disable ? null : TenantRespVO.Simple(tenant);
    }

    /// <summary>
    /// TenantServiceImpl#validTenant：存在、未禁用、未过期。
    /// </summary>
    public async Task ValidTenantAsync(long id)
    {
        var tenant = await repository.SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.TenantNotExists);
        if (tenant.Status == CommonStatus.Disable)
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantDisable, tenant.Name);
        }
        if (clock.IsExpired(tenant.ExpireTime))
        {
            throw ServiceException.Of(ErrorCodeConstants.TenantExpire, tenant.Name);
        }
    }
}

/// <summary>
/// 租户查询，对应 Java TenantMapper。表没有 tenant_id 列，只加未删除条件。
/// </summary>
internal sealed class TenantRepository
{
    public Task<List<TenantDO>> SelectByNameAsync(ISqlSugarClient db, string name) =>
        db.QueryableNoTenant<TenantDO>().Where(it => it.Name == name).OrderBy(it => it.Id).Take(2).ToListAsync();

    public Task<TenantDO?> SelectByIdAsync(ISqlSugarClient db, long id) =>
        FirstAsync(db.QueryableNoTenant<TenantDO>().Where(it => it.Id == id));

    public Task<List<TenantDO>> SelectListByStatusAsync(ISqlSugarClient db, int status) =>
        db.QueryableNoTenant<TenantDO>().Where(it => it.Status == status).OrderBy(it => it.Id).ToListAsync();

    /// <summary>
    /// TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites")，按主库方言（<see cref="SqlDialects.FindInSet"/>）。
    /// </summary>
    public Task<List<TenantDO>> SelectListByWebsiteAsync(ISqlSugarClient db, string website) =>
        db.QueryableNoTenant<TenantDO>().Where(db.FindInSet("@website", "websites"), new { website })
            .OrderBy(it => it.Id).ToListAsync();

    private static async Task<TenantDO?> FirstAsync(ISugarQueryable<TenantDO> query)
    {
        var rows = await query.Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }
}
