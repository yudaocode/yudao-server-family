using System.Globalization;
using SqlSugar;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.User;

/// <summary>
/// 管理员用户，对应 Java AdminUserServiceImpl（本阶段只有登录与令牌签发用到的部分）。
/// 登录、令牌签发的查询在没有登录用户的上下文里执行（Java 数据权限规则不生效），只按租户过滤。
/// </summary>
internal sealed class AdminUserService(DbFactory dbFactory, AdminUserRepository repository, AppClock clock)
{
    /// <summary>AdminUserServiceImpl#getUserByUsername（selectOne：同名多行按系统异常）。</summary>
    public async Task<AdminUserDO?> GetUserByUsernameAsync(TenantScope scope, string username)
    {
        var rows = await repository.SelectByUsernameAsync(dbFactory.Create(), scope, username).ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException($"{scope} 下有多个未删除的同名用户"),
        };
    }

    /// <summary>AdminUserServiceImpl#getUserByMobile（selectOne：同手机号多行按系统异常）；db 为 null 时用新句柄。</summary>
    public async Task<AdminUserDO?> GetUserByMobileAsync(ISqlSugarClient? db, TenantScope scope, string mobile)
    {
        var rows = await repository.SelectByMobileAsync(db ?? dbFactory.Create(), scope, mobile).ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException($"{scope} 下有多个未删除的同手机号用户"),
        };
    }

    /// <summary>AdminUserServiceImpl#getUser；db 为 null 时用新句柄。</summary>
    public Task<AdminUserDO?> GetUserAsync(ISqlSugarClient? db, TenantScope scope, long id) =>
        repository.SelectByIdAsync(db ?? dbFactory.Create(), scope, id);

    /// <summary>在调用方事务里对用户行加共享锁，返回未删除的用户；不存在时为 null。</summary>
    public Task<AdminUserDO?> LockForTokenAsync(ISqlSugarClient tx, TenantScope scope, long id) =>
        repository.LockForShareAsync(tx, scope, id);

    /// <summary>
    /// AdminUserServiceImpl#updateUserLogin：写 login_ip、login_date、update_time 与 updater（匿名为 NULL）。
    /// login_ip 原样写入（超长 IP 在此前写登录日志时已按系统异常失败，与 Java 一致）。
    /// </summary>
    public Task UpdateUserLoginAsync(TenantScope scope, long id, string ip, long? operatorId) =>
        repository.UpdateLoginAsync(dbFactory.Create(), scope, id, ip, operatorId, clock.Now());

    /// <summary>Spring BCryptPasswordEncoder#matches。</summary>
    public static bool IsPasswordMatch(string raw, string encoded) => PasswordEncoder.Matches(raw, encoded);
}

/// <summary>
/// 用户查询，对应 Java AdminUserMapper。system_users 带 tenant_id，经 <see cref="TenantQueries"/> 取查询。
/// </summary>
internal sealed class AdminUserRepository
{
    public Task<List<AdminUserDO>> SelectByUsernameAsync(ISqlSugarClient db, TenantScope scope, string username) =>
        db.TenantQueryable<AdminUserDO>(scope).Where(it => it.Username == username).OrderBy(it => it.Id).Take(2).ToListAsync();

    public Task<List<AdminUserDO>> SelectByMobileAsync(ISqlSugarClient db, TenantScope scope, string mobile) =>
        db.TenantQueryable<AdminUserDO>(scope).Where(it => it.Mobile == mobile).OrderBy(it => it.Id).Take(2).ToListAsync();

    public async Task<AdminUserDO?> SelectByIdAsync(ISqlSugarClient db, TenantScope scope, long id)
    {
        var rows = await db.TenantQueryable<AdminUserDO>(scope).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>
    /// 签发令牌前在事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。
    /// </summary>
    public async Task<AdminUserDO?> LockForShareAsync(ISqlSugarClient tx, TenantScope scope, long id)
    {
        var rows = await tx.TenantQueryable<AdminUserDO>(scope).Where(it => it.Id == id).ToListForShareAsync(tx).ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public Task UpdateLoginAsync(ISqlSugarClient db, TenantScope scope, long id, string ip, long? operatorId, DateTime now)
    {
        // updateById(new AdminUserDO()...)：填充列无条件写入，匿名登录时 updater 为 SQL NULL
        var updater = operatorId?.ToString(CultureInfo.InvariantCulture);
        return db.TenantUpdateable<AdminUserDO>(scope)
            .SetColumns(it => it.LoginIp == ip)
            .SetColumns(it => it.LoginDate == now)
            .SetColumns(it => it.UpdateTime == now)
            .SetColumns(it => it.Updater == updater)
            .Where(it => it.Id == id).ExecuteCommandAsync();
    }
}
