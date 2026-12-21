using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Dict;

/// <summary>管理后台 - 字典类型创建/修改 Request VO（DictTypeSaveReqVO）。</summary>
public sealed class DictTypeSaveReqVO
{
    public long? Id { get; set; }

    [NotBlank("字典名称不能为空")]
    [Size(0, 100, "字典类型名称长度不能超过100个字符")]
    public string? Name { get; set; }

    [NotNull("字典类型不能为空")]
    [Size(0, 100, "字典类型类型长度不能超过 100 个字符")]
    public string? Type { get; set; }

    [NotNull("状态不能为空")]
    public int? Status { get; set; }

    public string? Remark { get; set; }
}

/// <summary>管理后台 - 字典类型分页 Request VO（DictTypePageReqVO，接口参数带 @Valid）。</summary>
public sealed class DictTypePageReqVO : PageParam
{
    public string? Name { get; set; }

    [Size(0, 100, "字典类型类型长度不能超过100个字符")]
    public string? Type { get; set; }

    public int? Status { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>管理后台 - 字典类型信息 Response VO（DictTypeRespVO）。</summary>
public sealed class DictTypeRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Type { get; init; } = "";

    public int Status { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    internal static DictTypeRespVO Of(DictTypeDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Type = row.Type,
        Status = row.Status,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

/// <summary>管理后台 - 字典类型精简信息 Response VO（DictTypeSimpleRespVO）。</summary>
public sealed class DictTypeSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Type { get; init; } = "";

    internal static DictTypeSimpleRespVO Of(DictTypeDO row) => new() { Id = row.Id, Name = row.Name, Type = row.Type };
}

/// <summary>管理后台 - 字典数据创建/修改 Request VO（DictDataSaveReqVO）。</summary>
public sealed class DictDataSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("显示顺序不能为空")]
    public int? Sort { get; set; }

    [NotBlank("字典标签不能为空")]
    [Size(0, 100, "字典标签长度不能超过100个字符")]
    public string? Label { get; set; }

    [NotBlank("字典键值不能为空")]
    [Size(0, 100, "字典键值长度不能超过100个字符")]
    public string? Value { get; set; }

    [NotBlank("字典类型不能为空")]
    [Size(0, 100, "字典类型长度不能超过100个字符")]
    public string? DictType { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("修改状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }

    public string? ColorType { get; set; }

    public string? CssClass { get; set; }

    public string? Remark { get; set; }
}

/// <summary>管理后台 - 字典数据分页 Request VO（DictDataPageReqVO，接口参数带 @Valid）。</summary>
public sealed class DictDataPageReqVO : PageParam
{
    [Size(0, 100, "字典标签长度不能超过100个字符")]
    public string? Label { get; set; }

    [Size(0, 100, "字典类型类型长度不能超过100个字符")]
    public string? DictType { get; set; }

    [InEnum("修改状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }
}

/// <summary>管理后台 - 字典数据信息 Response VO（DictDataRespVO）。</summary>
public sealed class DictDataRespVO
{
    public long Id { get; init; }

    public int Sort { get; init; }

    public string Label { get; init; } = "";

    public string Value { get; init; } = "";

    public string DictType { get; init; } = "";

    public int Status { get; init; }

    public string? ColorType { get; init; }

    public string? CssClass { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    internal static DictDataRespVO Of(DictDataDO row) => new()
    {
        Id = row.Id,
        Sort = row.Sort,
        Label = row.Label,
        Value = row.Value,
        DictType = row.DictType,
        Status = row.Status,
        ColorType = row.ColorType,
        CssClass = row.CssClass,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

/// <summary>用户 App - 字典数据信息。</summary>
public sealed record AppDictDataRespVO(long Id, string Label, string Value, string DictType);

/// <summary>数据字典精简 Response VO（DictDataSimpleRespVO）。</summary>
public sealed class DictDataSimpleRespVO
{
    public string DictType { get; init; } = "";

    public string Value { get; init; } = "";

    public string Label { get; init; } = "";

    public string? ColorType { get; init; }

    public string? CssClass { get; init; }

    internal static DictDataSimpleRespVO Of(DictDataDO row) => new()
    {
        DictType = row.DictType,
        Value = row.Value,
        Label = row.Label,
        ColorType = row.ColorType,
        CssClass = row.CssClass,
    };
}
