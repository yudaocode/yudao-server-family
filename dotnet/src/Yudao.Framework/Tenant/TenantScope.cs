namespace Yudao.Framework.Tenant;

/// <summary>
/// 访问带 tenant_id 的表时的租户作用域，对应 Java TenantContextHolder + TenantDatabaseInterceptor。
/// Repository 方法通过参数接收它，用 <see cref="TenantQueries"/> 取已经加好租户条件的查询；
/// 租户不从上下文隐式读取，忽略租户只能显式写 <see cref="Ignore"/> 并给出原因。
/// </summary>
public readonly record struct TenantScope
{
    private TenantScope(long id, bool ignore, string? reason)
    {
        _id = id;
        IsIgnore = ignore;
        Reason = reason;
    }

    private readonly long _id;

    public bool IsIgnore { get; }

    public string? Reason { get; }

    /// <summary>按租户过滤与写入。</summary>
    public static TenantScope Of(long id) => new(id, false, null);

    /// <summary>忽略租户（Java @TenantIgnore / TenantUtils.executeIgnore），reason 写明依据。</summary>
    public static TenantScope Ignore(string reason) => new(0, true, reason);

    /// <summary>按租户过滤时的租户编号；忽略租户时抛出。</summary>
    public long Id => IsIgnore
        ? throw new InvalidOperationException($"忽略租户（{Reason}）时没有租户编号")
        : _id;

    /// <summary>租户编号；忽略租户时为 null。</summary>
    public long? IdOrNull => IsIgnore ? null : _id;

    /// <summary>
    /// 插入带租户的表时写入的租户编号；忽略租户的作用域不能写带租户的表（Java 此时 NPE）。
    /// </summary>
    public long InsertId => IsIgnore
        ? throw new InvalidOperationException($"忽略租户（{Reason}）时不能写入带租户的表")
        : _id;

    public override string ToString() => IsIgnore ? $"ignore({Reason})" : $"tenant({_id})";
}

/// <summary>
/// Java <c>@TenantIgnore</c>：接口不校验租户，数据访问忽略租户。
/// </summary>
[AttributeUsage(AttributeTargets.Method | AttributeTargets.Class)]
public sealed class TenantIgnoreAttribute : Attribute;
