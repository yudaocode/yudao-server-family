using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Notify;

public sealed class NotifyTemplateSaveReqVO
{
    public long? Id { get; set; }

    [NotEmpty("模版名称不能为空")]
    public string? Name { get; set; }

    [NotNull("模版编码不能为空")]
    public string? Code { get; set; }

    [NotNull("模版类型不能为空")]
    public int? Type { get; set; }

    [NotEmpty("发送人名称不能为空")]
    public string? Nickname { get; set; }

    [NotEmpty("模版内容不能为空")]
    public string? Content { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }

    public string? Remark { get; set; }
}

public sealed class NotifyTemplatePageReqVO : PageParam
{
    public string? Code { get; set; }

    public string? Name { get; set; }

    public int? Status { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class NotifyTemplateRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    public int Type { get; init; }

    public string Nickname { get; init; } = "";

    public string Content { get; init; } = "";

    public IReadOnlyList<string?>? Params { get; init; }

    public int Status { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>params 列按 JacksonTypeHandler 读取，读不出时抛异常（按系统异常）。</summary>
    internal static NotifyTemplateRespVO Of(NotifyTemplateDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Code = row.Code,
        Type = row.Type,
        Nickname = row.Nickname,
        Content = row.Content,
        Params = NotifyTemplateParams.Decode(row.Params),
        Status = row.Status,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

public sealed class NotifyTemplateSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    /// <summary>Java 的精简列表也读整行：params 列读不出时抛异常（按系统异常），不能跳过。</summary>
    internal static NotifyTemplateSimpleRespVO Of(NotifyTemplateDO row)
    {
        _ = NotifyTemplateParams.Decode(row.Params);
        return new() { Id = row.Id, Name = row.Name, Code = row.Code };
    }
}

public sealed class NotifyTemplateSendReqVO
{
    [NotNull("用户id不能为空")]
    public long? UserId { get; set; }

    [NotNull("用户类型不能为空")]
    public int? UserType { get; set; }

    [NotEmpty("模板编码不能为空")]
    public string? TemplateCode { get; set; }

    public JsonValue? TemplateParams { get; set; }
}

public sealed class NotifyMessagePageReqVO : PageParam
{
    public long? UserId { get; set; }

    public int? UserType { get; set; }

    public string? TemplateCode { get; set; }

    public int? TemplateType { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class NotifyMessageMyPageReqVO : PageParam
{
    public bool? ReadStatus { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class NotifyMessageRespVO
{
    public long Id { get; init; }

    public long UserId { get; init; }

    public int UserType { get; init; }

    public long TemplateId { get; init; }

    public string TemplateCode { get; init; } = "";

    public string TemplateNickname { get; init; } = "";

    public string TemplateContent { get; init; } = "";

    public int TemplateType { get; init; }

    /// <summary>库里的 JSON 按 Jackson 读成 Map 后经 yudao ObjectMapper 写出。</summary>
    public JsonValue? TemplateParams { get; init; }

    public bool ReadStatus { get; init; }

    public DateTime? ReadTime { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>template_params 列按 JacksonTypeHandler 读取，不是 JSON 对象时抛异常（按系统异常）。</summary>
    internal static NotifyMessageRespVO Of(NotifyMessageDO row) => new()
    {
        Id = row.Id,
        UserId = row.UserId,
        UserType = row.UserType,
        TemplateId = row.TemplateId,
        TemplateCode = row.TemplateCode,
        TemplateNickname = row.TemplateNickname,
        TemplateContent = row.TemplateContent,
        TemplateType = row.TemplateType,
        TemplateParams = NotifyTemplateParams.DecodeTemplateParams(row.TemplateParams),
        ReadStatus = row.ReadStatus,
        ReadTime = row.ReadTime,
        CreateTime = row.CreateTime,
    };
}
