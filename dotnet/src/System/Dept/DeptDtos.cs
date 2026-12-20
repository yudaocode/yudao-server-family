using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Dept;

/// <summary>
/// 管理后台 - 部门创建/修改 Request VO（DeptSaveReqVO）。
/// </summary>
public sealed class DeptSaveReqVO
{
    public long? Id { get; set; }

    [NotBlank("部门名称不能为空")]
    [Size(0, 30, "部门名称长度不能超过 30 个字符")]
    public string? Name { get; set; }

    public long? ParentId { get; set; }

    [NotNull("显示顺序不能为空")]
    public int? Sort { get; set; }

    public long? LeaderUserId { get; set; }

    [Size(0, 11, "联系电话长度不能超过11个字符")]
    public string? Phone { get; set; }

    [Email("邮箱格式不正确")]
    [Size(0, 50, "邮箱长度不能超过 50 个字符")]
    public string? Email { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("修改状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }
}

/// <summary>
/// 管理后台 - 部门列表 Request VO（DeptListReqVO，接口参数没有 @Valid）。
/// </summary>
public sealed class DeptListReqVO
{
    public string? Name { get; set; }

    public int? Status { get; set; }
}

/// <summary>
/// 管理后台 - 部门信息 Response VO（DeptRespVO）。
/// </summary>
public sealed class DeptRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public long ParentId { get; init; }

    public int Sort { get; init; }

    public long? LeaderUserId { get; init; }

    public string? Phone { get; init; }

    public string? Email { get; init; }

    public int Status { get; init; }

    public DateTime CreateTime { get; init; }

    internal static DeptRespVO Of(DeptDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        ParentId = row.ParentId,
        Sort = row.Sort,
        LeaderUserId = row.LeaderUserId,
        Phone = row.Phone,
        Email = row.Email,
        Status = row.Status,
        CreateTime = row.CreateTime,
    };
}

/// <summary>
/// 管理后台 - 部门精简信息 Response VO（DeptSimpleRespVO）。
/// </summary>
public sealed class DeptSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public long ParentId { get; init; }

    internal static DeptSimpleRespVO Of(DeptDO row) => new() { Id = row.Id, Name = row.Name, ParentId = row.ParentId };
}
