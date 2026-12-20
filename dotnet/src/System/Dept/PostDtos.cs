using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Dept;

/// <summary>
/// 管理后台 - 岗位创建/修改 Request VO（PostSaveReqVO）。
/// </summary>
public sealed class PostSaveReqVO
{
    public long? Id { get; set; }

    [NotBlank("岗位名称不能为空")]
    [Size(0, 50, "岗位名称长度不能超过 50 个字符")]
    public string? Name { get; set; }

    [NotBlank("岗位编码不能为空")]
    [Size(0, 64, "岗位编码长度不能超过64个字符")]
    public string? Code { get; set; }

    [NotNull("显示顺序不能为空")]
    public int? Sort { get; set; }

    [InEnum(0, 1)]
    public int? Status { get; set; }

    public string? Remark { get; set; }
}

/// <summary>
/// 管理后台 - 岗位分页 Request VO（PostPageReqVO，接口参数带 @Validated）。
/// </summary>
public sealed class PostPageReqVO : PageParam
{
    public string? Code { get; set; }

    public string? Name { get; set; }

    public int? Status { get; set; }
}

/// <summary>
/// 管理后台 - 岗位信息 Response VO（PostRespVO）。
/// </summary>
public sealed class PostRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    public int Sort { get; init; }

    public int Status { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    internal static PostRespVO Of(PostDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Code = row.Code,
        Sort = row.Sort,
        Status = row.Status,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

/// <summary>
/// 管理后台 - 岗位精简信息 Response VO（PostSimpleRespVO）。
/// </summary>
public sealed class PostSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    internal static PostSimpleRespVO Of(PostDO row) => new() { Id = row.Id, Name = row.Name };
}
