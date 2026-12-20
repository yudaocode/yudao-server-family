using System.Text.Json.Serialization;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itdate;

public sealed class ItDateSaveReqVO
{
    /// <summary>编号</summary>
    [JsonPropertyName("id")]
    public long? Id { get; set; }

    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    [NotEmpty("名字不能为空")]
    public string? Name { get; set; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    public DateOnly? Birthday { get; set; }

    /// <summary>到访日期</summary>
    [JsonPropertyName("visitDate")]
    public DateOnly? VisitDate { get; set; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    public DateTime? VisitTime { get; set; }
}

public sealed class ItDatePageReqVO : PageParam
{
    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    public string? Name { get; set; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    [JavaSchema]
    public DateOnly? Birthday { get; set; }

    /// <summary>到访日期</summary>
    [JsonPropertyName("visitDate")]
    public DateOnly?[]? VisitDate { get; set; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    [JavaSchema]
    public DateTime? VisitTime { get; set; }
}

public sealed class ItDateRespVO
{
    /// <summary>编号</summary>
    [JsonPropertyName("id")]
    public long Id { get; init; }

    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    public string? Name { get; init; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    public DateOnly? Birthday { get; init; }

    /// <summary>到访日期</summary>
    [JsonPropertyName("visitDate")]
    public DateOnly? VisitDate { get; init; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    public DateTime? VisitTime { get; init; }

    /// <summary>创建时间</summary>
    [JsonPropertyName("createTime")]
    public DateTime CreateTime { get; init; }

    internal static ItDateRespVO Of(ItDateDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Birthday = row.Birthday.HasValue ? DateOnly.FromDateTime(row.Birthday.Value) : null,
        VisitDate = row.VisitDate.HasValue ? DateOnly.FromDateTime(row.VisitDate.Value) : null,
        VisitTime = row.VisitTime,
        CreateTime = row.CreateTime,
    };
}
