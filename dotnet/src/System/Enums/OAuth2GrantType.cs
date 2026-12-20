namespace Yudao.Module.System.Enums;

/// <summary>
/// OAuth2 授权类型（模式），对应 Java OAuth2GrantTypeEnum。
/// </summary>
public static class OAuth2GrantType
{
    /// <summary>密码模式。</summary>
    public const string Password = "password";

    /// <summary>授权码模式。</summary>
    public const string AuthorizationCode = "authorization_code";

    /// <summary>简化模式。</summary>
    public const string Implicit = "implicit";

    /// <summary>客户端模式。</summary>
    public const string ClientCredentials = "client_credentials";

    /// <summary>刷新模式。</summary>
    public const string RefreshToken = "refresh_token";
}
