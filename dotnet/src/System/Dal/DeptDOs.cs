using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>
/// 部门 system_dept（带租户；受部门数据权限约束，条件列是 id）。
/// </summary>
[SugarTable("system_dept")]
internal sealed class DeptDO : TenantBaseDO
{
    /// <summary>根部门的父编号（Java DeptDO.PARENT_ID_ROOT）。</summary>
    public const long ParentIdRoot = 0;

    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public long ParentId { get; set; }

    public int Sort { get; set; }

    public long? LeaderUserId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Phone { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Email { get; set; }

    public int Status { get; set; }
}

/// <summary>
/// 岗位 system_post（Java PostDO 继承 BaseDO、没有 @TenantIgnore；表有 tenant_id 列，租户插件按租户隔离）。
/// </summary>
[SugarTable("system_post")]
internal sealed class PostDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Code { get; set; } = "";

    public int Sort { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}

/// <summary>
/// 用户与岗位关联 system_user_post（带租户）。
/// </summary>
[SugarTable("system_user_post")]
internal sealed class UserPostDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public long PostId { get; set; }
}

/// <summary>
/// 字典类型 system_dict_type（Java @TenantIgnore 的 DictTypeDO：表没有 tenant_id 列）。
/// </summary>
[SugarTable("system_dict_type")]
internal sealed class DictTypeDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Type { get; set; } = "";

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public DateTime? DeletedTime { get; set; }
}

/// <summary>
/// 字典数据 system_dict_data（Java @TenantIgnore 的 DictDataDO：表没有 tenant_id 列）。
/// </summary>
[SugarTable("system_dict_data")]
internal sealed class DictDataDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public int Sort { get; set; }

    public string Label { get; set; } = "";

    public string Value { get; set; } = "";

    public string DictType { get; set; } = "";

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ColorType { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? CssClass { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}
