using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Notice;

public sealed class NoticeSaveReqVO
{
    public long? Id { get; set; }

    [NotBlank("公告标题不能为空")]
    [Size(0, 50, "公告标题不能超过50个字符")]
    public string? Title { get; set; }

    [NotNull("公告类型不能为空")]
    public int? Type { get; set; }

    public string? Content { get; set; }

    public int? Status { get; set; }
}

public sealed class NoticePageReqVO : PageParam
{
    public string? Title { get; set; }

    public int? Status { get; set; }
}

public sealed class NoticeRespVO
{
    public long Id { get; init; }

    public string Title { get; init; } = "";

    public int Type { get; init; }

    public string? Content { get; init; }

    public int? Status { get; init; }

    public DateTime CreateTime { get; init; }

    internal static NoticeRespVO Of(NoticeDO row) => new()
    {
        Id = row.Id,
        Title = row.Title,
        Type = row.Type,
        Content = row.Content,
        Status = row.Status,
        CreateTime = row.CreateTime,
    };
}

/// <summary>
/// 推送的公告：NoticeDO 经 Jackson 序列化，先输出父类 BaseDO 的字段（createTime、updateTime、creator、updater、deleted），
/// 再输出 id、title、type、content、status；NoticeDO 继承 BaseDO，没有 tenantId。
/// </summary>
internal sealed class NoticePushContent
{
    public DateTime CreateTime { get; init; }

    public DateTime UpdateTime { get; init; }

    public string? Creator { get; init; }

    public string? Updater { get; init; }

    public bool Deleted { get; init; }

    public long Id { get; init; }

    public string Title { get; init; } = "";

    public int Type { get; init; }

    public string? Content { get; init; }

    public int? Status { get; init; }

    public static NoticePushContent Of(NoticeDO row) => new()
    {
        CreateTime = row.CreateTime,
        UpdateTime = row.UpdateTime,
        Creator = row.Creator,
        Updater = row.Updater,
        Deleted = row.Deleted,
        Id = row.Id,
        Title = row.Title,
        Type = row.Type,
        Content = row.Content,
        Status = row.Status,
    };
}
