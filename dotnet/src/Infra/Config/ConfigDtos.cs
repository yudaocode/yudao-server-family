using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Config;

/// <summary>管理后台 - 参数配置创建/修改 Request VO（ConfigSaveReqVO）。</summary>
public sealed class ConfigSaveReqVO
{
    public long? Id { get; set; }

    [NotEmpty("参数分组不能为空")]
    [Size(0, 50, "参数名称不能超过 50 个字符")]
    public string? Category { get; set; }

    [NotBlank("参数名称不能为空")]
    [Size(0, 100, "参数名称不能超过 100 个字符")]
    public string? Name { get; set; }

    [NotBlank("参数键名长度不能为空")]
    [Size(0, 100, "参数键名长度不能超过 100 个字符")]
    public string? Key { get; set; }

    [NotBlank("参数键值不能为空")]
    [Size(0, 500, "参数键值长度不能超过 500 个字符")]
    public string? Value { get; set; }

    [NotNull("是否可见不能为空")]
    public bool? Visible { get; set; }

    public string? Remark { get; set; }
}

/// <summary>管理后台 - 参数配置分页 Request VO（ConfigPageReqVO，接口参数带 @Valid）。</summary>
public sealed class ConfigPageReqVO : PageParam
{
    public string? Name { get; set; }

    public string? Key { get; set; }

    public int? Type { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>管理后台 - 参数配置信息 Response VO（ConfigRespVO）。</summary>
public sealed class ConfigRespVO
{
    public long Id { get; init; }

    public string Category { get; init; } = "";

    public string Name { get; init; } = "";

    public string Key { get; init; } = "";

    public string Value { get; init; } = "";

    public int Type { get; init; }

    public bool Visible { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    internal static ConfigRespVO Of(ConfigDO row) => new()
    {
        Id = row.Id,
        Category = row.Category,
        Name = row.Name,
        Key = row.ConfigKey,
        Value = row.Value,
        Type = row.Type,
        Visible = row.Visible,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}
