using System.Text.Json.Serialization;
using Yudao.Framework.Common.Validation;

namespace Yudao.Module.System.OAuth2;

public sealed class OAuth2OpenAccessTokenRespVO
{
    [JsonPropertyName("access_token")]
    public string AccessToken { get; init; } = "";

    [JsonPropertyName("refresh_token")]
    public string RefreshToken { get; init; } = "";

    [JsonPropertyName("token_type")]
    public string TokenType { get; init; } = "";

    /// <summary>剩余有效时间，单位秒。</summary>
    [JsonPropertyName("expires_in")]
    public long ExpiresIn { get; init; }

    /// <summary>授权范围，多个用空格分隔。</summary>
    public string? Scope { get; init; }
}

public sealed class OAuth2OpenCheckTokenRespVO
{
    [JsonPropertyName("user_id")]
    public long UserId { get; init; }

    [JsonPropertyName("user_type")]
    public int UserType { get; init; }

    [JsonPropertyName("tenant_id")]
    public long TenantId { get; init; }

    [JsonPropertyName("client_id")]
    public string ClientId { get; init; } = "";

    public List<string?>? Scopes { get; init; }

    [JsonPropertyName("access_token")]
    public string AccessToken { get; init; } = "";

    /// <summary>过期时间，单位秒的时间戳。</summary>
    public long Exp { get; init; }
}

public sealed class OAuth2OpenAuthorizeInfoRespVO
{
    public required OAuth2OpenClientRespVO Client { get; init; }

    /// <summary>按客户端登记的顺序，key 为 scope，value 为是否已批准。</summary>
    public required IReadOnlyList<OAuth2ScopeRespVO> Scopes { get; init; }
}

public sealed record OAuth2OpenClientRespVO(string Name, string Logo);

public sealed record OAuth2ScopeRespVO(string? Key, bool Value);

public sealed class OAuth2UserInfoRespVO
{
    public long Id { get; init; }

    public string Username { get; init; } = "";

    public string Nickname { get; init; } = "";

    public string? Email { get; init; }

    public string? Mobile { get; init; }

    public int? Sex { get; init; }

    public string? Avatar { get; init; }

    public OAuth2UserRefRespVO? Dept { get; init; }

    /// <summary>用户没有岗位时为 null。</summary>
    public IReadOnlyList<OAuth2UserRefRespVO>? Posts { get; init; }
}

/// <summary>用户所在部门、岗位的编号与名称。</summary>
public sealed record OAuth2UserRefRespVO(long Id, string Name);

public sealed class OAuth2UserUpdateReqVO
{
    [Size(0, 30, "用户昵称长度不能超过 30 个字符")]
    public string? Nickname { get; set; }

    [Email("邮箱格式不正确")]
    [Size(0, 50, "邮箱长度不能超过 50 个字符")]
    public string? Email { get; set; }

    [Length(11, 11, "手机号长度必须 11 位")]
    public string? Mobile { get; set; }

    public int? Sex { get; set; }
}
