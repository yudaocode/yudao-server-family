namespace Yudao.Module.System.OAuth2;

/// <summary>
/// OAuth2 客户端、授权码与令牌用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class OAuth2Tables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_oauth2_client", ["id", "client_id", "secret", "name", "logo", "description", "status", "access_token_validity_seconds",
            "refresh_token_validity_seconds", "redirect_uris", "authorized_grant_types", "scopes", "auto_approve_scopes", "authorities",
            "resource_ids", "additional_information", "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_oauth2_code", ["id", "user_id", "user_type", "code", "client_id", "scopes", "expires_time", "redirect_uri", "state",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_oauth2_approve", ["id", "user_id", "user_type", "client_id", "scope", "approved", "expires_time",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_oauth2_access_token", ["id", "user_id", "user_type", "user_info", "access_token", "refresh_token", "client_id", "scopes",
            "expires_time", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_oauth2_refresh_token", ["id", "user_id", "refresh_token", "user_type", "client_id", "scopes", "expires_time",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
