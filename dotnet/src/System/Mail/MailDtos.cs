using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Notify;

namespace Yudao.Module.System.Mail;

public sealed class MailAccountSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("邮箱不能为空")]
    [Email("必须是 Email 格式")]
    public string? Mail { get; set; }

    [NotNull("用户名不能为空")]
    public string? Username { get; set; }

    [NotNull("密码必填")]
    public string? Password { get; set; }

    [NotNull("SMTP 服务器域名不能为空")]
    public string? Host { get; set; }

    [NotNull("SMTP 服务器端口不能为空")]
    public int? Port { get; set; }

    [NotNull("是否开启 ssl 必填")]
    public bool? SslEnable { get; set; }

    [NotNull("是否开启 starttls 必填")]
    public bool? StarttlsEnable { get; set; }

    [NotNull("SMTP 读取超时不能为空")]
    [Min(0, "SMTP 读取超时不能小于 0")]
    [Max(65535, "SMTP 读取超时不能大于 65535")]
    public int? Timeout { get; set; }
}

public sealed class MailAccountPageReqVO : PageParam
{
    public string? Mail { get; set; }

    public string? Username { get; set; }
}

public sealed class MailAccountRespVO
{
    public long Id { get; init; }

    public string Mail { get; init; } = "";

    public string Username { get; init; } = "";

    public string Password { get; init; } = "";

    public string Host { get; init; } = "";

    public int Port { get; init; }

    public bool SslEnable { get; init; }

    public bool StarttlsEnable { get; init; }

    public int Timeout { get; init; }

    public DateTime CreateTime { get; init; }

    internal static MailAccountRespVO Of(MailAccountDO row) => new()
    {
        Id = row.Id,
        Mail = row.Mail,
        Username = row.Username,
        Password = row.Password,
        Host = row.Host,
        Port = row.Port,
        SslEnable = row.SslEnable,
        StarttlsEnable = row.StarttlsEnable,
        Timeout = row.Timeout,
        CreateTime = row.CreateTime,
    };
}

public sealed class MailAccountSimpleRespVO
{
    public long Id { get; init; }

    public string Mail { get; init; } = "";
}

public sealed class MailTemplateSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("名称不能为空")]
    public string? Name { get; set; }

    [NotNull("模版编号不能为空")]
    public string? Code { get; set; }

    [NotNull("发送的邮箱账号编号不能为空")]
    public long? AccountId { get; set; }

    public string? Nickname { get; set; }

    [NotEmpty("标题不能为空")]
    public string? Title { get; set; }

    [NotEmpty("内容不能为空")]
    public string? Content { get; set; }

    [NotNull("状态不能为空")]
    public int? Status { get; set; }

    public string? Remark { get; set; }
}

public sealed class MailTemplatePageReqVO : PageParam
{
    public int? Status { get; set; }

    public string? Code { get; set; }

    public string? Name { get; set; }

    public long? AccountId { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class MailTemplateRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    public long AccountId { get; init; }

    public string? Nickname { get; init; }

    public string Title { get; init; } = "";

    public string Content { get; init; } = "";

    public IReadOnlyList<string?>? Params { get; init; }

    public int Status { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>params 列按 JacksonTypeHandler 读取，读不出时抛异常（按系统异常）。</summary>
    internal static MailTemplateRespVO Of(MailTemplateDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Code = row.Code,
        AccountId = row.AccountId,
        Nickname = row.Nickname,
        Title = row.Title,
        Content = row.Content,
        Params = MailTemplateParams.Decode(row.Params),
        Status = row.Status,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

public sealed class MailTemplateSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    /// <summary>Java 的精简列表也读整行：params 列读不出时抛异常（按系统异常），不能跳过。</summary>
    internal static MailTemplateSimpleRespVO Of(MailTemplateDO row)
    {
        _ = MailTemplateParams.Decode(row.Params);
        return new() { Id = row.Id, Name = row.Name, Code = row.Code };
    }
}

public sealed class MailTemplateSendReqVO
{
    /// <summary>null 成员保留：Java 按 Validator.isEmail 过滤（null 不合法），不报错。</summary>
    [NotEmpty("接收邮箱不能为空")]
    [KeepNullMembers]
    public List<string?>? ToMails { get; set; }

    [KeepNullMembers]
    public List<string?>? CcMails { get; set; }

    [KeepNullMembers]
    public List<string?>? BccMails { get; set; }

    [NotNull("模板编码不能为空")]
    public string? TemplateCode { get; set; }

    public JsonValue? TemplateParams { get; set; }
}

public sealed class MailLogPageReqVO : PageParam
{
    public long? UserId { get; set; }

    public int? UserType { get; set; }

    public string? ToMail { get; set; }

    public long? AccountId { get; set; }

    public long? TemplateId { get; set; }

    public int? SendStatus { get; set; }

    public DateTime?[]? SendTime { get; set; }
}

public sealed class MailLogRespVO
{
    public long Id { get; init; }

    public long? UserId { get; init; }

    public int? UserType { get; init; }

    public List<string>? ToMails { get; init; }

    public List<string>? CcMails { get; init; }

    public List<string>? BccMails { get; init; }

    public long AccountId { get; init; }

    public string FromMail { get; init; } = "";

    public long TemplateId { get; init; }

    public string TemplateCode { get; init; } = "";

    public string? TemplateNickname { get; init; }

    public string TemplateTitle { get; init; } = "";

    public string TemplateContent { get; init; } = "";

    /// <summary>库里的 JSON 按 Jackson 读成 Map 后经 yudao ObjectMapper 写出。</summary>
    public JsonValue? TemplateParams { get; init; }

    public int SendStatus { get; init; }

    public DateTime? SendTime { get; init; }

    public string? SendMessageId { get; init; }

    public string? SendException { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>收件人列按 StringListTypeHandler 读取（StrUtil.splitTrim）；template_params 不是 JSON 对象时抛异常（按系统异常）。</summary>
    internal static MailLogRespVO Of(MailLogDO row) => new()
    {
        Id = row.Id,
        UserId = row.UserId,
        UserType = row.UserType,
        ToMails = MailTemplateParams.SplitMails(row.ToMails),
        CcMails = MailTemplateParams.SplitMails(row.CcMails),
        BccMails = MailTemplateParams.SplitMails(row.BccMails),
        AccountId = row.AccountId,
        FromMail = row.FromMail,
        TemplateId = row.TemplateId,
        TemplateCode = row.TemplateCode,
        TemplateNickname = row.TemplateNickname,
        TemplateTitle = row.TemplateTitle,
        TemplateContent = row.TemplateContent,
        TemplateParams = NotifyTemplateParams.DecodeTemplateParams(row.TemplateParams, "system_mail_log.template_params"),
        SendStatus = row.SendStatus,
        SendTime = row.SendTime,
        SendMessageId = row.SendMessageId,
        SendException = row.SendException,
        CreateTime = row.CreateTime,
    };
}
