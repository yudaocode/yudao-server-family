using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using IValidatableObject = System.ComponentModel.DataAnnotations.IValidatableObject;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.OAuth2;

/// <summary>
/// 管理后台 - OAuth2 客户端创建/修改 Request VO。列表字段（OAuth2ClientDO 的 JacksonTypeHandler 列）的 null 成员照 Java 保留并写成 JSON
/// <c>null</c>（如 <c>["a",null,"b"]</c>）；redirectUris 的每个元素按 Java OAuth2ClientSaveReqVO.java:55 的 <c>@NotEmpty @URL</c> 校验，
/// null 元素违反 <c>@NotEmpty</c>，报「重定向的 URI 不能为空」。
/// </summary>
public sealed class OAuth2ClientSaveReqVO : IValidatableObject
{
    public long? Id { get; set; }

    [NotNull("客户端编号不能为空")]
    public string? ClientId { get; set; }

    [NotNull("客户端密钥不能为空")]
    public string? Secret { get; set; }

    [NotNull("应用名不能为空")]
    public string? Name { get; set; }

    [NotNull("应用图标不能为空")]
    [Url("应用图标的地址不正确")]
    public string? Logo { get; set; }

    public string? Description { get; set; }

    [NotNull("状态不能为空")]
    public int? Status { get; set; }

    [NotNull("访问令牌的有效期不能为空")]
    public int? AccessTokenValiditySeconds { get; set; }

    [NotNull("刷新令牌的有效期不能为空")]
    public int? RefreshTokenValiditySeconds { get; set; }

    [NotNull("可重定向的 URI 地址不能为空")]
    public List<string?>? RedirectUris { get; set; }

    [NotNull("授权类型不能为空")]
    public List<string?>? AuthorizedGrantTypes { get; set; }

    public List<string?>? Scopes { get; set; }

    public List<string?>? AutoApproveScopes { get; set; }

    public List<string?>? Authorities { get; set; }

    public List<string?>? ResourceIds { get; set; }

    public string? AdditionalInformation { get; set; }

    /// <summary>
    /// <c>List&lt;@NotEmpty @URL String&gt; redirectUris</c> 的元素校验，与 <c>@AssertTrue isAdditionalInformationJson</c>
    /// （StrUtil.isEmpty 或 hutool JSONUtil.isTypeJSON）。
    /// </summary>
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        foreach (var uri in RedirectUris ?? [])
        {
            if (string.IsNullOrEmpty(uri))
            {
                yield return new ValidationResult("重定向的 URI 不能为空", ["redirectUris"]);
                yield break;
            }
            if (!UrlSpec.CanParse(uri))
            {
                yield return new ValidationResult("重定向的 URI 格式不正确", ["redirectUris"]);
                yield break;
            }
        }
        if (!string.IsNullOrEmpty(AdditionalInformation) && !IsTypeJson(AdditionalInformation))
        {
            yield return new ValidationResult("附加信息必须是 JSON 格式", ["additionalInformationJson"]);
        }
    }

    /// <summary>hutool JSONUtil.isTypeJSON：按 hutool StrUtil.trim 去掉首尾空白后以 <c>{}</c> 或 <c>[]</c> 包裹（只看首尾字符，不解析）。</summary>
    internal static bool IsTypeJson(string text)
    {
        var start = 0;
        var end = text.Length;
        while (start < end && StringUtils.IsBlankChar(text[start]))
        {
            start++;
        }
        while (end > start && StringUtils.IsBlankChar(text[end - 1]))
        {
            end--;
        }
        if (end - start < 2)
        {
            return false;
        }
        var (first, last) = (text[start], text[end - 1]);
        return (first == '{' && last == '}') || (first == '[' && last == ']');
    }
}

public sealed class OAuth2ClientPageReqVO : PageParam
{
    public string? Name { get; set; }

    public int? Status { get; set; }
}

public sealed class OAuth2ClientRespVO
{
    public long Id { get; init; }

    public string ClientId { get; init; } = "";

    public string Secret { get; init; } = "";

    public string Name { get; init; } = "";

    public string Logo { get; init; } = "";

    public string? Description { get; init; }

    public int Status { get; init; }

    public int AccessTokenValiditySeconds { get; init; }

    public int RefreshTokenValiditySeconds { get; init; }

    public List<string?>? RedirectUris { get; init; }

    public List<string?>? AuthorizedGrantTypes { get; init; }

    public List<string?>? Scopes { get; init; }

    public List<string?>? AutoApproveScopes { get; init; }

    public List<string?>? Authorities { get; init; }

    public List<string?>? ResourceIds { get; init; }

    public string? AdditionalInformation { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>列表列按 JacksonTypeHandler 读取，不是字符串数组时报错（系统异常）。</summary>
    internal static OAuth2ClientRespVO Of(OAuth2ClientDO row) => new()
    {
        Id = row.Id,
        ClientId = row.ClientId,
        Secret = row.Secret,
        Name = row.Name,
        Logo = row.Logo,
        Description = row.Description,
        Status = row.Status,
        AccessTokenValiditySeconds = row.AccessTokenValiditySeconds,
        RefreshTokenValiditySeconds = row.RefreshTokenValiditySeconds,
        RedirectUris = JacksonStringList.Decode(row.RedirectUris, "OAuth2 客户端的 redirect_uris"),
        AuthorizedGrantTypes = JacksonStringList.Decode(row.AuthorizedGrantTypes, "OAuth2 客户端的 authorized_grant_types"),
        Scopes = JacksonStringList.Decode(row.Scopes, "OAuth2 客户端的 scopes"),
        AutoApproveScopes = JacksonStringList.Decode(row.AutoApproveScopes, "OAuth2 客户端的 auto_approve_scopes"),
        Authorities = JacksonStringList.Decode(row.Authorities, "OAuth2 客户端的 authorities"),
        ResourceIds = JacksonStringList.Decode(row.ResourceIds, "OAuth2 客户端的 resource_ids"),
        AdditionalInformation = row.AdditionalInformation,
        CreateTime = row.CreateTime,
    };
}

public sealed class OAuth2AccessTokenPageReqVO : PageParam
{
    public long? UserId { get; set; }

    public int? UserType { get; set; }

    public string? ClientId { get; set; }
}

public sealed class OAuth2AccessTokenRespVO
{
    public long Id { get; init; }

    public string AccessToken { get; init; } = "";

    public string RefreshToken { get; init; } = "";

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string ClientId { get; init; } = "";

    public DateTime CreateTime { get; init; }

    public DateTime ExpiresTime { get; init; }

    internal static OAuth2AccessTokenRespVO Of(OAuth2AccessTokenDO row) => new()
    {
        Id = row.Id,
        AccessToken = row.AccessToken,
        RefreshToken = row.RefreshToken,
        UserId = row.UserId,
        UserType = row.UserType,
        ClientId = row.ClientId,
        CreateTime = row.CreateTime,
        ExpiresTime = row.ExpiresTime,
    };
}
