using System.Globalization;
using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Framework.Tenant;

/// <summary>
/// 带租户、逻辑删除条件的查询与写入入口（Framework/Db 的统一入口）。Repository 只从这里取查询，不各自拼租户和删除条件。
/// </summary>
public static class TenantQueries
{
    /// <summary>
    /// 带 tenant_id 的表：未删除，且按作用域过滤租户（忽略租户时不加租户条件）。
    /// </summary>
    public static ISugarQueryable<T> TenantQueryable<T>(this ISqlSugarClient db, TenantScope scope) where T : TenantBaseDO, new()
    {
        var query = db.Queryable<T>().Where(it => it.Deleted == false);
        if (scope.IsIgnore)
        {
            return query;
        }
        var tenantId = scope.Id;
        return query.Where(it => it.TenantId == tenantId);
    }

    /// <summary>
    /// 没有 tenant_id 的表（Java @TenantIgnore 实体或本身无租户列）：只加未删除条件。
    /// </summary>
    public static ISugarQueryable<T> QueryableNoTenant<T>(this ISqlSugarClient db) where T : BaseDO, new() =>
        db.Queryable<T>().Where(it => it.Deleted == false);

    /// <summary>
    /// 带 tenant_id 的表的更新：未删除且按作用域过滤租户；调用方再用 SetColumns 显式指定要写的列。
    /// </summary>
    public static IUpdateable<T> TenantUpdateable<T>(this ISqlSugarClient db, TenantScope scope) where T : TenantBaseDO, new()
    {
        var update = db.Updateable<T>().Where(it => it.Deleted == false);
        if (scope.IsIgnore)
        {
            return update;
        }
        var tenantId = scope.Id;
        return update.Where(it => it.TenantId == tenantId);
    }

    /// <summary>
    /// 插入一行并返回自增主键：写 create_time、update_time；operatorId 为本次请求的登录用户时写 creator、updater，
    /// 匿名请求不写这两列（取列默认值，对应 MyBatis-Plus 不插入 null 字段）。带租户的表由调用方先写好 TenantId。
    /// </summary>
    public static async Task<long> InsertAsync<T>(this ISqlSugarClient db, T row, DateTime now, long? operatorId) where T : BaseDO, new()
    {
        row.CreateTime = now;
        row.UpdateTime = now;
        row.Deleted = false;
        if (operatorId is { } id)
        {
            row.Creator = row.Updater = id.ToString(CultureInfo.InvariantCulture);
            return await db.Insertable(row).ExecuteReturnBigIdentityAsync().ConfigureAwait(false);
        }
        return await db.Insertable(row).IgnoreColumns(it => new { it.Creator, it.Updater })
            .ExecuteReturnBigIdentityAsync().ConfigureAwait(false);
    }
}
