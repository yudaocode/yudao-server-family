using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>
/// 站内信模板 system_notify_template（Java NotifyTemplateDO 标注 @TenantIgnore，表没有 tenant_id，所有租户共用）。
/// params 为 JacksonTypeHandler 写的 <c>List&lt;String&gt;</c> JSON，读取规则见 NotifyTemplateParams。
/// </summary>
[SugarTable("system_notify_template")]
internal sealed class NotifyTemplateDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Code { get; set; } = "";

    public int Type { get; set; }

    public string Nickname { get; set; } = "";

    public string Content { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Params { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}

/// <summary>
/// 站内信 system_notify_message（Java NotifyMessageDO 继承 BaseDO、没有 @TenantIgnore；表有 tenant_id 列，按租户隔离）。
/// template_params 为 JacksonTypeHandler 写的 <c>Map&lt;String, Object&gt;</c> JSON，NOT NULL 没有默认值：为 null 时插入不写该列，
/// 由数据库报错（同 Java 的 NOT_NULL 插入策略）。
/// </summary>
[SugarTable("system_notify_message")]
internal sealed class NotifyMessageDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public int UserType { get; set; }

    public long TemplateId { get; set; }

    public string TemplateCode { get; set; } = "";

    public int TemplateType { get; set; }

    public string TemplateNickname { get; set; } = "";

    public string TemplateContent { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? TemplateParams { get; set; }

    public bool ReadStatus { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? ReadTime { get; set; }
}
