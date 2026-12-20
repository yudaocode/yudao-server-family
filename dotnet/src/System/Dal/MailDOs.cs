using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>邮箱账号 system_mail_account（Java MailAccountDO 标注 @TenantIgnore，表没有 tenant_id）。密码明文存取，同 Java。</summary>
[SugarTable("system_mail_account")]
internal sealed class MailAccountDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Mail { get; set; } = "";

    public string Username { get; set; } = "";

    public string Password { get; set; } = "";

    public string Host { get; set; } = "";

    public int Port { get; set; }

    public bool SslEnable { get; set; }

    public bool StarttlsEnable { get; set; }

    /// <summary>SMTP 读取超时（毫秒），0 表示不限制。</summary>
    public int Timeout { get; set; }
}

/// <summary>
/// 邮件模板 system_mail_template（Java MailTemplateDO 标注 @TenantIgnore，表没有 tenant_id）。params 为 JacksonTypeHandler 写的
/// <c>List&lt;String&gt;</c> JSON，读写规则同站内信模板（NotifyTemplateParams）。
/// </summary>
[SugarTable("system_mail_template")]
internal sealed class MailTemplateDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Code { get; set; } = "";

    public long AccountId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Nickname { get; set; }

    public string Title { get; set; } = "";

    public string Content { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Params { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}

/// <summary>
/// 邮件日志 system_mail_log（Java MailLogDO 标注 @TenantIgnore，表没有 tenant_id）。收件、抄送、密送按 StringListTypeHandler 逗号连接；
/// template_params 为 JacksonTypeHandler 写的 <c>Map&lt;String, Object&gt;</c> JSON，NOT NULL 没有默认值：为 null 时插入不写该列，由数据库报错
/// （同 Java 的 NOT_NULL 插入策略）。
/// </summary>
[SugarTable("system_mail_log")]
internal sealed class MailLogDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    [SugarColumn(IsNullable = true)]
    public long? UserId { get; set; }

    [SugarColumn(IsNullable = true)]
    public int? UserType { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ToMails { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? CcMails { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? BccMails { get; set; }

    public long AccountId { get; set; }

    public string FromMail { get; set; } = "";

    public long TemplateId { get; set; }

    public string TemplateCode { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? TemplateNickname { get; set; }

    public string TemplateTitle { get; set; } = "";

    public string TemplateContent { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? TemplateParams { get; set; }

    public int SendStatus { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? SendTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? SendMessageId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? SendException { get; set; }
}
