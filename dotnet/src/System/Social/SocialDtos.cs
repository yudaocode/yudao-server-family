using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using IValidatableObject = System.ComponentModel.DataAnnotations.IValidatableObject;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Social.Provider;

namespace Yudao.Module.System.Social;

/// <summary>
/// 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 varchar(256)），见 dotnet/AGENTS.md「社交登录的差异」。
/// </summary>
public static class SocialAuthParams
{
    public const int MaxChars = 256;
    public const string CodeTooLong = "授权码长度不能超过 256 个字符";
    public const string StateTooLong = "state 长度不能超过 256 个字符";

    /// <summary>按字符（Unicode 码点）计数，null 通过。</summary>
    public static bool WithinLength(string? value) => value is null || value.EnumerateRunes().Count() <= MaxChars;

    /// <summary>授权码、state 的长度校验结果（先授权码后 state，各只报一条）。</summary>
    public static IEnumerable<ValidationResult> Validate(string? code, string? state)
    {
        if (!WithinLength(code))
        {
            yield return new ValidationResult(CodeTooLong, ["code"]);
        }
        else if (!WithinLength(state))
        {
            yield return new ValidationResult(StateTooLong, ["state"]);
        }
    }
}

public sealed class SocialClientSaveReqVO : IValidatableObject
{
    public long? Id { get; set; }

    [NotNull("应用名不能为空")]
    public string? Name { get; set; }

    [NotNull("社交平台的类型不能为空")]
    [InEnum(10, 20, 30, 31, 32, 34, 40, 50, 60)]
    public int? SocialType { get; set; }

    [NotNull("用户类型不能为空")]
    [InEnum(1, 2)]
    public int? UserType { get; set; }

    [NotNull("客户端编号不能为空")]
    public string? ClientId { get; set; }

    [NotNull("客户端密钥不能为空")]
    public string? ClientSecret { get; set; }

    public string? AgentId { get; set; }

    public string? PublicKey { get; set; }

    [NotNull("状态不能为空")]
    [InEnum(0, 1)]
    public int? Status { get; set; }

    /// <summary>Java @AssertTrue isAgentIdValid、isPublicKeyValid（StrUtil.isEmpty）。</summary>
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (SocialType == SocialSources.TypeWeChatEnterprise && string.IsNullOrEmpty(AgentId))
        {
            yield return new ValidationResult("agentId 不能为空", ["agentIdValid"]);
        }
        if (SocialType == SocialSources.TypeAlipayMini && string.IsNullOrEmpty(PublicKey))
        {
            yield return new ValidationResult("publicKey 不能为空", ["publicKeyValid"]);
        }
    }
}

public sealed class SocialClientPageReqVO : PageParam
{
    public string? Name { get; set; }

    public int? SocialType { get; set; }

    public int? UserType { get; set; }

    public string? ClientId { get; set; }

    public int? Status { get; set; }
}

/// <summary>与 Java 一样返回密钥（编辑表单回显）。</summary>
public sealed class SocialClientRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public int SocialType { get; init; }

    public int UserType { get; init; }

    public string ClientId { get; init; } = "";

    public string ClientSecret { get; init; } = "";

    public string? AgentId { get; init; }

    public string? PublicKey { get; init; }

    public int Status { get; init; }

    public DateTime CreateTime { get; init; }

    internal static SocialClientRespVO Of(SocialClientDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        SocialType = row.SocialType,
        UserType = row.UserType,
        ClientId = row.ClientId,
        ClientSecret = row.ClientSecret,
        AgentId = row.AgentId,
        PublicKey = row.PublicKey,
        Status = row.Status,
        CreateTime = row.CreateTime,
    };
}

public sealed class SocialUserBindReqVO : IValidatableObject
{
    [NotNull("社交平台的类型不能为空")]
    [InEnum(10, 20, 30, 31, 32, 34, 40, 50, 60)]
    public int? Type { get; set; }

    [NotEmpty("授权码不能为空")]
    public string? Code { get; set; }

    [NotEmpty("state 不能为空")]
    public string? State { get; set; }

    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext) => SocialAuthParams.Validate(Code, State);
}

/// <summary>接口参数没有 @Valid，不校验。</summary>
public sealed class SocialUserUnbindReqVO
{
    public int? Type { get; set; }

    public string? Openid { get; set; }
}

public sealed class SocialUserPageReqVO : PageParam
{
    public int? Type { get; set; }

    public string? Nickname { get; set; }

    public string? Openid { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>
/// 绑定列表只填编号、类型、openid、昵称、头像，其余为 null（同 Java）。详情与分页不返回可复用的授权材料：token、code、state 为 null，
/// 原始数据去掉凭据字段、不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。
/// </summary>
public sealed class SocialUserRespVO
{
    public long Id { get; init; }

    public int Type { get; init; }

    public string Openid { get; init; } = "";

    public string? Token { get; init; }

    public string? RawTokenInfo { get; init; }

    public string? Nickname { get; init; }

    public string? Avatar { get; init; }

    public string? RawUserInfo { get; init; }

    public string? Code { get; init; }

    public string? State { get; init; }

    public DateTime? CreateTime { get; init; }

    public DateTime? UpdateTime { get; init; }

    internal static SocialUserRespVO Of(SocialUserDO row) => new()
    {
        Id = row.Id,
        Type = row.Type,
        Openid = row.Openid,
        RawTokenInfo = SocialJson.ScrubJson(row.RawTokenInfo),
        Nickname = row.Nickname,
        Avatar = row.Avatar,
        RawUserInfo = SocialJson.ScrubJson(row.RawUserInfo),
        CreateTime = row.CreateTime,
        UpdateTime = row.UpdateTime,
    };

    internal static SocialUserRespVO BriefOf(SocialUserDO row) => new()
    {
        Id = row.Id,
        Type = row.Type,
        Openid = row.Openid,
        Nickname = row.Nickname,
        Avatar = row.Avatar,
    };
}
