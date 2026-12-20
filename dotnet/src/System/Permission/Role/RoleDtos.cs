using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Permission.Role;

/// <summary>管理后台 - 角色创建/更新 Request VO（RoleSaveReqVO）。</summary>
public sealed class RoleSaveReqVO
{
    public long? Id { get; set; }

    [NotBlank("角色名称不能为空")]
    [Size(0, 30, "角色名称长度不能超过 30 个字符")]
    public string? Name { get; set; }

    [NotBlank("角色标志不能为空")]
    [Size(0, 100, "角色标志长度不能超过 100 个字符")]
    public string? Code { get; set; }

    [NotNull("显示顺序不能为空")]
    public int? Sort { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }

    [Size(0, 500, "备注长度不能超过 500 个字符")]
    public string? Remark { get; set; }
}

/// <summary>管理后台 - 角色分页 Request VO（RolePageReqVO，接口参数没有 @Valid）。</summary>
public sealed class RolePageReqVO : PageParam
{
    public string? Name { get; set; }

    public string? Code { get; set; }

    public int? Status { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>管理后台 - 角色精简信息 Response VO（RoleSimpleRespVO）。</summary>
public sealed class RoleSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    internal static RoleSimpleRespVO Of(RoleDO row) => new() { Id = row.Id, Name = row.Name };
}

/// <summary>管理后台 - 角色信息 Response VO（RoleRespVO）。</summary>
public sealed class RoleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    public int Sort { get; init; }

    public int Status { get; init; }

    public int Type { get; init; }

    public string? Remark { get; init; }

    public int DataScope { get; init; }

    /// <summary>Set&lt;Long&gt;：按 Java HashSet 的顺序输出；列为空串时为 null；历史数据里的 null 成员照 Java 输出。</summary>
    public IReadOnlyList<long?>? DataScopeDeptIds { get; init; }

    public DateTime CreateTime { get; init; }

    internal static RoleRespVO Of(RoleDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Code = row.Code,
        Sort = row.Sort,
        Status = row.Status,
        Type = row.Type,
        Remark = row.Remark,
        DataScope = row.DataScope,
        DataScopeDeptIds = JsonLongSet.ParseWithNulls(row.DataScopeDeptIds) is { } ids ? HashSetUtils.OrderWithNulls(ids) : null,
        CreateTime = row.CreateTime,
    };
}
