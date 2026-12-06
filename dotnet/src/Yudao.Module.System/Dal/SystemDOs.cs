using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>
/// 管理员用户 system_users（带租户；受部门数据权限约束，登录与令牌签发的查询不经过数据范围）。
/// </summary>
[SugarTable("system_users")]
internal sealed class AdminUserDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Username { get; set; } = "";

    public string Password { get; set; } = "";

    public string Nickname { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public long? DeptId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? PostIds { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Email { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Mobile { get; set; }

    public int? Sex { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Avatar { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? LoginIp { get; set; }

    public DateTime? LoginDate { get; set; }
}

/// <summary>
/// 租户 system_tenant（Java @TenantIgnore：表本身没有 tenant_id 列）。
/// </summary>
[SugarTable("system_tenant")]
internal sealed class TenantDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public long? ContactUserId { get; set; }

    public string ContactName { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? ContactMobile { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Websites { get; set; }

    public long PackageId { get; set; }

    public DateTime ExpireTime { get; set; }

    public int AccountCount { get; set; }
}

/// <summary>
/// OAuth2 客户端 system_oauth2_client（没有 tenant_id 列）。
/// </summary>
[SugarTable("system_oauth2_client")]
internal sealed class OAuth2ClientDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string ClientId { get; set; } = "";

    public int Status { get; set; }

    public int AccessTokenValiditySeconds { get; set; }

    public int RefreshTokenValiditySeconds { get; set; }
}

/// <summary>
/// 访问令牌 system_oauth2_access_token（带租户；按令牌值识别时全局查询，依据 Java selectByAccessToken 的 @TenantIgnore）。
/// </summary>
[SugarTable("system_oauth2_access_token")]
internal sealed class OAuth2AccessTokenDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public int UserType { get; set; }

    public string UserInfo { get; set; } = "";

    public string AccessToken { get; set; } = "";

    public string RefreshToken { get; set; } = "";

    public string ClientId { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Scopes { get; set; }

    public DateTime ExpiresTime { get; set; }
}

/// <summary>
/// 刷新令牌 system_oauth2_refresh_token（带租户；按令牌值识别时全局查询，依据 Java selectByRefreshToken 的 @TenantIgnore）。
/// </summary>
[SugarTable("system_oauth2_refresh_token")]
internal sealed class OAuth2RefreshTokenDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public string RefreshToken { get; set; } = "";

    public int UserType { get; set; }

    public string ClientId { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Scopes { get; set; }

    public DateTime ExpiresTime { get; set; }
}

/// <summary>
/// 角色 system_role（带租户）。
/// </summary>
[SugarTable("system_role")]
internal sealed class RoleDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Code { get; set; } = "";

    public int Sort { get; set; }

    public int DataScope { get; set; }

    public string DataScopeDeptIds { get; set; } = "";

    public int Status { get; set; }

    public int Type { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}

/// <summary>
/// 菜单 system_menu（Java @TenantIgnore 的 MenuDO：表本身没有 tenant_id 列）。
/// </summary>
[SugarTable("system_menu")]
internal sealed class MenuDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Permission { get; set; } = "";

    public int Type { get; set; }

    public int Sort { get; set; }

    public long ParentId { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Path { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Icon { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Component { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ComponentName { get; set; }

    public int Status { get; set; }

    public bool Visible { get; set; }

    public bool KeepAlive { get; set; }

    public bool AlwaysShow { get; set; }
}

/// <summary>
/// 用户与角色关联 system_user_role（带租户）。
/// </summary>
[SugarTable("system_user_role")]
internal sealed class UserRoleDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long UserId { get; set; }

    public long RoleId { get; set; }
}

/// <summary>
/// 角色与菜单关联 system_role_menu（带租户）。
/// </summary>
[SugarTable("system_role_menu")]
internal sealed class RoleMenuDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long RoleId { get; set; }

    public long MenuId { get; set; }
}

/// <summary>
/// 登录日志 system_login_log（带租户）。
/// </summary>
[SugarTable("system_login_log")]
internal sealed class LoginLogDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long LogType { get; set; }

    public string TraceId { get; set; } = "";

    public long UserId { get; set; }

    public int UserType { get; set; }

    public string Username { get; set; } = "";

    public int Result { get; set; }

    public string UserIp { get; set; } = "";

    public string UserAgent { get; set; } = "";
}
