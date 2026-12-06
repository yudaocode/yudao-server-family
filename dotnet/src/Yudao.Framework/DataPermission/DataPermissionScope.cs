using System.Globalization;
using SqlSugar;

namespace Yudao.Framework.DataPermission;

/// <summary>
/// 部门数据权限，对应 Java DeptDataPermissionRespDTO。
/// </summary>
public sealed record DeptDataPermissionResp(bool All, bool Self, IReadOnlyList<long> DeptIds)
{
    public static readonly DeptDataPermissionResp AllData = new(true, false, []);
}

/// <summary>
/// Repository 的数据范围参数，对应 Java yudao-spring-boot-starter-biz-data-permission 的 DeptDataPermissionRule 与
/// <c>@DataPermission(enable = false)</c>。只作用于 system_users（dept_id、id）和 system_dept（id），由这两个 Repository
/// 显式拼条件，不做通用的 SQL 改写；查询、计数、更新与删除都加条件（Java 规则对 SELECT、UPDATE、DELETE 生效）。条件形态：
/// <list type="bullet">
/// <item>全部数据权限、忽略：不加条件；</item>
/// <item>部门条件 <c>dept_col IN (...)</c> 与本人条件 <c>user_col = 登录用户</c> 取并集；</item>
/// <item>两者都没有时恒为假（Java 生成 <c>null = null</c>）。</item>
/// </list>
/// </summary>
public sealed class DataPermissionScope
{
    private DataPermissionScope(long userId, DeptDataPermissionResp permission, string? ignoreReason)
    {
        UserId = userId;
        Permission = permission;
        IgnoreReason = ignoreReason;
    }

    /// <summary>登录管理员的数据范围。</summary>
    public static DataPermissionScope Of(long userId, DeptDataPermissionResp permission) => new(userId, permission, null);

    /// <summary>
    /// 不过滤，reason 写明依据：Java <c>@DataPermission(enable = false)</c>、<c>DataPermissionUtils.executeIgnore</c>，
    /// 或 Java 规则本身不生效的情形（未登录、非管理员、跨租户访问 skipPermissionCheck）。
    /// </summary>
    public static DataPermissionScope Ignore(string reason) => new(0, DeptDataPermissionResp.AllData, reason);

    public long UserId { get; }

    public DeptDataPermissionResp Permission { get; }

    /// <summary>不过滤的原因，过滤时为 null。</summary>
    public string? IgnoreReason { get; }

    public bool IsIgnore => IgnoreReason is not null;

    /// <summary>
    /// 条件 SQL，不加条件时为 null。部门编号是整数，直接写进 SQL。
    /// </summary>
    /// <param name="deptColumn">部门列（system_dept 是 id，system_users 是 dept_id）。</param>
    /// <param name="userColumn">本人列（system_users 是 id，system_dept 没有）。</param>
    public string? Condition(string deptColumn, string? userColumn)
    {
        if (IsIgnore || Permission.All)
        {
            return null;
        }
        var hasDept = Permission.DeptIds.Count > 0;
        var hasUser = Permission.Self && userColumn is not null;
        var dept = hasDept ? $"{deptColumn} IN ({string.Join(",", Permission.DeptIds.Select(id => id.ToString(CultureInfo.InvariantCulture)))})" : null;
        var user = hasUser ? $"{userColumn} = {UserId.ToString(CultureInfo.InvariantCulture)}" : null;
        return (dept, user) switch
        {
            (not null, not null) => $"({dept} OR {user})",
            (not null, null) => dept,
            (null, not null) => user,
            // 既不能看部门也不能看自己，或表没有本人列：恒为假
            _ => "1 = 0",
        };
    }

    /// <summary>DeptServiceImpl#validateDeptListDataScope：部门是否在可操作范围内。</summary>
    public bool AllowsDept(long deptId) => IsIgnore || Permission.All || Permission.DeptIds.Contains(deptId);

    /// <summary>validateDeptListDataScope 对 null 部门编号的判定：只有跳过校验或全部数据权限时通过。</summary>
    public bool AllowsNullDept => IsIgnore || Permission.All;

    public override string ToString() => IsIgnore ? $"DataPermission(ignore: {IgnoreReason})" : $"DataPermission(user {UserId})";
}

/// <summary>
/// 把数据范围条件加到查询与更新上。
/// </summary>
public static class DataPermissionQueries
{
    public static ISugarQueryable<T> DataScope<T>(this ISugarQueryable<T> query, DataPermissionScope scope, string deptColumn, string? userColumn)
    {
        var condition = scope.Condition(deptColumn, userColumn);
        return condition is null ? query : query.Where(condition);
    }

    public static IUpdateable<T> DataScope<T>(this IUpdateable<T> update, DataPermissionScope scope, string deptColumn, string? userColumn)
        where T : class, new()
    {
        var condition = scope.Condition(deptColumn, userColumn);
        return condition is null ? update : update.Where(condition);
    }
}
