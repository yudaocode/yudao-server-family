using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Notify;

namespace Yudao.Module.System.Sms;

public sealed class SmsChannelSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("短信签名不能为空")]
    public string? Signature { get; set; }

    [NotNull("渠道编码不能为空")]
    public string? Code { get; set; }

    [NotNull("启用状态不能为空")]
    public int? Status { get; set; }

    public string? Remark { get; set; }

    [NotNull("短信 API 的账号不能为空")]
    public string? ApiKey { get; set; }

    public string? ApiSecret { get; set; }

    [Url("回调 URL 格式不正确")]
    public string? CallbackUrl { get; set; }
}

public sealed class SmsChannelPageReqVO : PageParam
{
    public int? Status { get; set; }

    public string? Signature { get; set; }

    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? CreateTime { get; set; }
}

public sealed class SmsChannelRespVO
{
    public long Id { get; init; }

    public string Signature { get; init; } = "";

    public string Code { get; init; } = "";

    public int Status { get; init; }

    public string? Remark { get; init; }

    public string ApiKey { get; init; } = "";

    public string? ApiSecret { get; init; }

    public string? CallbackUrl { get; init; }

    public DateTime CreateTime { get; init; }

    internal static SmsChannelRespVO Of(SmsChannelDO row) => new()
    {
        Id = row.Id,
        Signature = row.Signature,
        Code = row.Code,
        Status = row.Status,
        Remark = row.Remark,
        ApiKey = row.ApiKey,
        ApiSecret = row.ApiSecret,
        CallbackUrl = row.CallbackUrl,
        CreateTime = row.CreateTime,
    };
}

public sealed class SmsChannelSimpleRespVO
{
    public long Id { get; init; }

    public string Signature { get; init; } = "";

    public string Code { get; init; } = "";
}

public sealed class SmsTemplateSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("短信类型不能为空")]
    public int? Type { get; set; }

    [NotNull("开启状态不能为空")]
    public int? Status { get; set; }

    [NotNull("模板编码不能为空")]
    public string? Code { get; set; }

    [NotNull("模板名称不能为空")]
    public string? Name { get; set; }

    [NotNull("模板内容不能为空")]
    public string? Content { get; set; }

    public string? Remark { get; set; }

    [NotNull("短信 API 的模板编号不能为空")]
    public string? ApiTemplateId { get; set; }

    [NotNull("短信渠道编号不能为空")]
    public long? ChannelId { get; set; }
}

public sealed class SmsTemplatePageReqVO : PageParam
{
    public int? Type { get; set; }

    public int? Status { get; set; }

    public string? Code { get; set; }

    public string? Content { get; set; }

    public string? ApiTemplateId { get; set; }

    public long? ChannelId { get; set; }

    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? CreateTime { get; set; }
}

public sealed class SmsTemplateRespVO
{
    public long Id { get; init; }

    public int Type { get; init; }

    public int Status { get; init; }

    public string Code { get; init; } = "";

    public string Name { get; init; } = "";

    public string Content { get; init; } = "";

    public IReadOnlyList<string?>? Params { get; init; }

    public string? Remark { get; init; }

    public string ApiTemplateId { get; init; } = "";

    public long ChannelId { get; init; }

    public string ChannelCode { get; init; } = "";

    public DateTime CreateTime { get; init; }

    /// <summary>params 列按 JacksonTypeHandler 读取，读不出时抛异常（按系统异常）。</summary>
    internal static SmsTemplateRespVO Of(SmsTemplateDO row) => new()
    {
        Id = row.Id,
        Type = row.Type,
        Status = row.Status,
        Code = row.Code,
        Name = row.Name,
        Content = row.Content,
        Params = SmsTemplateParams.Decode(row.Params),
        Remark = row.Remark,
        ApiTemplateId = row.ApiTemplateId,
        ChannelId = row.ChannelId,
        ChannelCode = row.ChannelCode,
        CreateTime = row.CreateTime,
    };
}

public sealed class SmsTemplateSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Code { get; init; } = "";

    /// <summary>Java 的精简列表也读整行：params 列读不出时抛异常（按系统异常），不能跳过。</summary>
    internal static SmsTemplateSimpleRespVO Of(SmsTemplateDO row)
    {
        _ = SmsTemplateParams.Decode(row.Params);
        return new() { Id = row.Id, Name = row.Name, Code = row.Code };
    }
}

public sealed class SmsTemplateSendReqVO
{
    [NotNull("手机号不能为空")]
    public string? Mobile { get; set; }

    [NotNull("模板编码不能为空")]
    public string? TemplateCode { get; set; }

    public JsonValue? TemplateParams { get; set; }
}

public sealed class SmsLogPageReqVO : PageParam
{
    public long? ChannelId { get; set; }

    public long? TemplateId { get; set; }

    public string? Mobile { get; set; }

    public int? SendStatus { get; set; }

    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? SendTime { get; set; }

    public int? ReceiveStatus { get; set; }

    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? ReceiveTime { get; set; }
}

public sealed class SmsLogRespVO
{
    public long Id { get; init; }

    public long ChannelId { get; init; }

    public string ChannelCode { get; init; } = "";

    public long TemplateId { get; init; }

    public string TemplateCode { get; init; } = "";

    public int TemplateType { get; init; }

    public string TemplateContent { get; init; } = "";

    /// <summary>库里的 JSON 按 Jackson 读成 Map 后经 yudao ObjectMapper 写出；认证验证码模板的 code 遮蔽。</summary>
    public JsonValue? TemplateParams { get; init; }

    public string ApiTemplateId { get; init; } = "";

    public string Mobile { get; init; } = "";

    public long? UserId { get; init; }

    public int? UserType { get; init; }

    public int SendStatus { get; init; }

    public DateTime? SendTime { get; init; }

    public string? ApiSendCode { get; init; }

    public string? ApiSendMsg { get; init; }

    public string? ApiRequestId { get; init; }

    public string? ApiSerialNo { get; init; }

    public int ReceiveStatus { get; init; }

    public DateTime? ReceiveTime { get; init; }

    public string? ApiReceiveCode { get; init; }

    public string? ApiReceiveMsg { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>
    /// template_params 列按 JacksonTypeHandler 读取，不是 JSON 对象时抛异常（按系统异常）。认证验证码模板的日志读出时遮蔽验证码，库里
    /// Java 或旧版写入的明文不返回。
    /// </summary>
    internal static SmsLogRespVO Of(SmsLogDO row)
    {
        var (parameters, content) = SmsTemplateParams.MaskStoredCode(row.TemplateCode,
            NotifyTemplateParams.DecodeTemplateParams(row.TemplateParams, "system_sms_log.template_params"), row.TemplateContent);
        return new SmsLogRespVO
        {
            Id = row.Id,
            ChannelId = row.ChannelId,
            ChannelCode = row.ChannelCode,
            TemplateId = row.TemplateId,
            TemplateCode = row.TemplateCode,
            TemplateType = row.TemplateType,
            TemplateContent = content,
            TemplateParams = parameters,
            ApiTemplateId = row.ApiTemplateId,
            Mobile = row.Mobile,
            UserId = row.UserId,
            UserType = row.UserType,
            SendStatus = row.SendStatus,
            SendTime = row.SendTime,
            ApiSendCode = row.ApiSendCode,
            ApiSendMsg = row.ApiSendMsg,
            ApiRequestId = row.ApiRequestId,
            ApiSerialNo = row.ApiSerialNo,
            ReceiveStatus = row.ReceiveStatus,
            ReceiveTime = row.ReceiveTime,
            ApiReceiveCode = row.ApiReceiveCode,
            ApiReceiveMsg = row.ApiReceiveMsg,
            CreateTime = row.CreateTime,
        };
    }
}
