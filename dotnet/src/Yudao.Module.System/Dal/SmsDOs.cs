using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>短信渠道 system_sms_channel（Java SmsChannelDO 标注 @TenantIgnore，表没有 tenant_id）。</summary>
[SugarTable("system_sms_channel")]
internal sealed class SmsChannelDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Signature { get; set; } = "";

    public string Code { get; set; } = "";

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public string ApiKey { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? ApiSecret { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? CallbackUrl { get; set; }
}

/// <summary>
/// 短信模板 system_sms_template（Java SmsTemplateDO 标注 @TenantIgnore，表没有 tenant_id）。params 为 JacksonTypeHandler 写的
/// <c>List&lt;String&gt;</c> JSON，读写规则同站内信模板（NotifyTemplateParams）。
/// </summary>
[SugarTable("system_sms_template")]
internal sealed class SmsTemplateDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public int Type { get; set; }

    public int Status { get; set; }

    public string Code { get; set; } = "";

    public string Name { get; set; } = "";

    public string Content { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Params { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public string ApiTemplateId { get; set; } = "";

    public long ChannelId { get; set; }

    public string ChannelCode { get; set; } = "";
}

/// <summary>
/// 短信日志 system_sms_log（Java SmsLogDO 标注 @TenantIgnore，表没有 tenant_id）。template_params 为 JacksonTypeHandler 写的
/// <c>Map&lt;String, Object&gt;</c> JSON，NOT NULL 没有默认值：为 null 时插入不写该列，由数据库报错（同 Java 的 NOT_NULL 插入策略）。
/// </summary>
[SugarTable("system_sms_log")]
internal sealed class SmsLogDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long ChannelId { get; set; }

    public string ChannelCode { get; set; } = "";

    public long TemplateId { get; set; }

    public string TemplateCode { get; set; } = "";

    public int TemplateType { get; set; }

    public string TemplateContent { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? TemplateParams { get; set; }

    public string ApiTemplateId { get; set; } = "";

    public string Mobile { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public long? UserId { get; set; }

    [SugarColumn(IsNullable = true)]
    public int? UserType { get; set; }

    public int SendStatus { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? SendTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiSendCode { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiSendMsg { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiRequestId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiSerialNo { get; set; }

    public int ReceiveStatus { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? ReceiveTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiReceiveCode { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ApiReceiveMsg { get; set; }
}

/// <summary>
/// 手机验证码 system_sms_code。Java SmsCodeDO 标注 @TenantIgnore、不写 tenant_id（恒为默认值 0）；这里写入签发时的请求租户，使用时须一致
/// （dotnet/AGENTS.md 第 13 节）。used 为 IntegerBooleanTypeHandler 的 tinyint，1 为已使用。
/// </summary>
[SugarTable("system_sms_code")]
internal sealed class SmsCodeDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Mobile { get; set; } = "";

    public string Code { get; set; } = "";

    public int Scene { get; set; }

    public string CreateIp { get; set; } = "";

    public int TodayIndex { get; set; }

    public int Used { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? UsedTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? UsedIp { get; set; }
}
