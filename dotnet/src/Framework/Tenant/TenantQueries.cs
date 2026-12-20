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
    /// 没有 tenant_id 的表的更新：只加未删除条件。
    /// </summary>
    public static IUpdateable<T> UpdateableNoTenant<T>(this ISqlSugarClient db) where T : BaseDO, new() =>
        db.Updateable<T>().Where(it => it.Deleted == false);

    /// <summary>
    /// 按 DefaultDBFieldHandler#updateFill 补 update_time；operatorId 为本次请求的登录用户时补 updater。
    /// </summary>
    public static IUpdateable<T> UpdateFill<T>(this IUpdateable<T> update, DateTime now, long? operatorId) where T : BaseDO, new()
    {
        update = update.SetColumns(it => it.UpdateTime == now);
        if (operatorId is { } id)
        {
            var updater = id.ToString(CultureInfo.InvariantCulture);
            update = update.SetColumns(it => it.Updater == updater);
        }
        return update;
    }

    /// <summary>
    /// 逻辑删除：MyBatis-Plus 3.5 对继承 BaseDO 的实体执行 deleteById / deleteByIds 时生成
    /// <c>SET updater=?, update_time=?, deleted=1 ... AND deleted=0</c>（Go 实测，见 go/internal/framework/db.MarkDeletedBy）。
    /// update 已带好未删除、租户与主键条件，返回受影响的行数。
    /// </summary>
    public static Task<int> MarkDeletedAsync<T>(this IUpdateable<T> update, DateTime now, long? operatorId) where T : BaseDO, new() =>
        update.SetColumns(it => it.Deleted == true).UpdateFill(now, operatorId).ExecuteCommandAsync();

    /// <summary>
    /// 按条件的逻辑删除：MyBatis-Plus 的 delete(Wrapper) 只生成 <c>SET deleted=1 ... AND deleted=0</c>，不补 updater、update_time
    /// （与 Go db.MarkDeleted 一致）。
    /// </summary>
    public static Task<int> MarkDeletedWithoutFillAsync<T>(this IUpdateable<T> update) where T : BaseDO, new() =>
        update.SetColumns(it => it.Deleted == true).ExecuteCommandAsync();

    /// <summary>
    /// 插入一行并返回主键：写 create_time、update_time；operatorId 为本次请求的登录用户时写 creator、updater。
    /// 值为 null 的列不写（取列默认值，对应 MyBatis-Plus 默认的 NOT_NULL 插入策略），所以匿名请求不写 creator、updater。
    /// 带租户的表由调用方先写好 TenantId。MySQL 用自增列；PostgreSQL 的表没有默认值，先取序列（<see cref="SequenceName"/>）的 nextval
    /// 写进主键再插入（Java 在 PostgreSQL 上的 <c>IdType.INPUT</c> + <c>@KeySequence</c>）。
    /// </summary>
    public static async Task<long> InsertAsync<T>(this ISqlSugarClient db, T row, DateTime now, long? operatorId) where T : BaseDO, new()
    {
        Fill(row, now, operatorId);
        if (db.IsPostgreSql())
        {
            return await InsertWithSequenceAsync(db, row).ConfigureAwait(false);
        }
        return await db.Insertable(row).IgnoreColumns(ignoreNullColumn: true).ExecuteReturnBigIdentityAsync().ConfigureAwait(false);
    }

    /// <summary>
    /// 请求带编号的插入：MyBatis-Plus 自增主键（IdType.AUTO）在实体 id 非 null 时把它写进 INSERT，主键冲突照常报错。
    /// 编号为 null 或 0（MySQL 对 0 照样自增）时与 <see cref="InsertAsync{T}(ISqlSugarClient, T, DateTime, long?)"/> 相同；
    /// 否则调用方先把编号写进 row 的主键属性，这里关闭自增列忽略后插入并返回该编号。
    /// PostgreSQL 上请求里的编号不生效：MyBatis <c>SelectKeyGenerator</c> 在插入前无条件用序列值覆盖主键（与 Go 相同）。
    /// </summary>
    public static async Task<long> InsertAsync<T>(this ISqlSugarClient db, T row, DateTime now, long? operatorId, long? explicitId)
        where T : BaseDO, new()
    {
        if (explicitId is not { } id || id == 0 || db.IsPostgreSql())
        {
            return await db.InsertAsync(row, now, operatorId).ConfigureAwait(false);
        }
        Fill(row, now, operatorId);
        await ExplicitIdInsertable(db, row).ExecuteCommandAsync().ConfigureAwait(false);
        return id;
    }

    private static void Fill<T>(T row, DateTime now, long? operatorId) where T : BaseDO
    {
        row.CreateTime = now;
        row.UpdateTime = now;
        row.Deleted = false;
        row.Creator = row.Updater = operatorId?.ToString(CultureInfo.InvariantCulture);
    }

    /// <summary>
    /// PostgreSQL 主键序列：<c>&lt;表名&gt;_seq</c>，Java <c>@KeySequence</c> 不同名的照原样登记。9be291b 只有刷新令牌：<c>OAuth2RefreshTokenDO</c> 与
    /// <c>OAuth2AccessTokenDO</c> 都是 <c>system_oauth2_access_token_seq</c>，两张表共用，<c>system_oauth2_refresh_token_seq</c> 不用
    /// （修订前 Family 写过的库按 dotnet/AGENTS.md 第 13 节执行一次 postgresql-after-import.sql）。
    /// </summary>
    internal static string SequenceName(string table) =>
        SequenceOverrides.TryGetValue(table, out var sequence) ? sequence : table + "_seq";

    private static readonly Dictionary<string, string> SequenceOverrides = new(StringComparer.Ordinal)
    {
        ["system_oauth2_refresh_token"] = "system_oauth2_access_token_seq",
    };

    private static async Task<long> InsertWithSequenceAsync<T>(ISqlSugarClient db, T row) where T : BaseDO, new()
    {
        var entity = db.EntityMaintenance.GetEntityInfo<T>();
        var key = entity.Columns.Single(column => column.IsPrimarykey);
        var id = await db.Ado.GetLongAsync("SELECT nextval('" + SequenceName(entity.DbTableName) + "')").ConfigureAwait(false);
        var keyType = Nullable.GetUnderlyingType(key.PropertyInfo.PropertyType) ?? key.PropertyInfo.PropertyType;
        key.PropertyInfo.SetValue(row, Convert.ChangeType(id, keyType, CultureInfo.InvariantCulture));
        await ExplicitIdInsertable(db, row).ExecuteCommandAsync().ConfigureAwait(false);
        return id;
    }

    /// <summary>
    /// 带主键列、跳过 null 列的插入。SqlSugar 的 IgnoreColumns(ignoreNullColumn) 会按它的 isOffIdentity 参数（默认 false）
    /// 重置 OffIdentity，所以由这个参数一并打开，不能先调 OffIdentity()。
    /// </summary>
    internal static IInsertable<T> ExplicitIdInsertable<T>(ISqlSugarClient db, T row) where T : BaseDO, new() =>
        db.Insertable(row).IgnoreColumns(ignoreNullColumn: true, isOffIdentity: true);
}
