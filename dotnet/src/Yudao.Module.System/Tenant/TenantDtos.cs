using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Tenant;

/// <summary>
/// 管理后台 - 租户 Response VO，字段顺序与 Java TenantRespVO 一致；登录前接口只填 id、name，其余为 null。
/// </summary>
public sealed class TenantRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string? ContactName { get; init; }

    public string? ContactMobile { get; init; }

    public int? Status { get; init; }

    public IReadOnlyList<string>? Websites { get; init; }

    public long? PackageId { get; init; }

    public DateTime? ExpireTime { get; init; }

    public int? AccountCount { get; init; }

    public DateTime? CreateTime { get; init; }

    internal static TenantRespVO Simple(TenantDO row) => new() { Id = row.Id, Name = row.Name };
}
