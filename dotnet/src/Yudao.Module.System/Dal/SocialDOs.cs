using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>
/// system_social_client（SocialClientDO）：按租户；同租户、平台、用户类型唯一。agent_id、public_key 可空。
/// </summary>
[SugarTable("system_social_client")]
internal sealed class SocialClientDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public int SocialType { get; set; }

    public int UserType { get; set; }

    public string ClientId { get; set; } = "";

    public string ClientSecret { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? AgentId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? PublicKey { get; set; }

    public int Status { get; set; }
}

/// <summary>
/// system_social_user（SocialUserDO）：按租户。本服务不保存可复用的授权材料：token、state 为 NULL，code 为空串
/// （dotnet/AGENTS.md「社交登录的差异」）；库里 Java 写入的旧数据照常读出。
/// </summary>
[SugarTable("system_social_user")]
internal sealed class SocialUserDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public int Type { get; set; }

    public string Openid { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Token { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? RawTokenInfo { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Nickname { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Avatar { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? RawUserInfo { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Code { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? State { get; set; }
}

/// <summary>
/// system_social_user_bind（SocialUserBindDO）：按租户，用户与社交用户的绑定。
/// </summary>
[SugarTable("system_social_user_bind")]
internal sealed class SocialUserBindDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public int UserType { get; set; }

    public int SocialType { get; set; }

    public long SocialUserId { get; set; }
}
