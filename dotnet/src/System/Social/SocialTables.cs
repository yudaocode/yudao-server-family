namespace Yudao.Module.System.Social;

/// <summary>
/// 社交客户端、社交用户与绑定用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class SocialTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_social_client", ["id", "name", "social_type", "user_type", "client_id", "client_secret", "agent_id", "public_key", "status",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_social_user", ["id", "type", "openid", "token", "raw_token_info", "nickname", "avatar", "raw_user_info", "code", "state",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_social_user_bind", ["id", "user_id", "user_type", "social_type", "social_user_id",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
