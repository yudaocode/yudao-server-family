using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Options;
using Yudao.Framework.Security;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Logger;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Security;
using Yudao.Module.System.Tenant;
using Yudao.Module.System.User;

namespace Yudao.Module.System;

/// <summary>
/// System 模块的服务注册与启动检查。Controller 由 Server 以 ApplicationPart 加入 MVC。
/// </summary>
public static class SystemModule
{
    /// <summary>
    /// 本阶段用到的表与列，启动时只读检查。
    /// </summary>
    public static IReadOnlyDictionary<string, string[]> RequiredColumns { get; } = new Dictionary<string, string[]>
    {
        ["system_users"] = ["id", "username", "password", "nickname", "dept_id", "email", "avatar", "status", "login_ip", "login_date",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_tenant"] = ["id", "name", "status", "websites", "expire_time", "deleted"],
        ["system_oauth2_client"] = ["id", "client_id", "status", "access_token_validity_seconds", "refresh_token_validity_seconds", "deleted"],
        ["system_oauth2_access_token"] = ["id", "user_id", "user_type", "user_info", "access_token", "refresh_token", "client_id", "scopes",
            "expires_time", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_oauth2_refresh_token"] = ["id", "user_id", "refresh_token", "user_type", "client_id", "scopes", "expires_time",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_role"] = ["id", "code", "status", "deleted", "tenant_id"],
        ["system_menu"] = ["id", "name", "permission", "type", "sort", "parent_id", "path", "icon", "component", "component_name",
            "status", "visible", "keep_alive", "always_show", "deleted"],
        ["system_user_role"] = ["id", "user_id", "role_id", "deleted", "tenant_id"],
        ["system_role_menu"] = ["id", "role_id", "menu_id", "deleted", "tenant_id"],
        ["system_login_log"] = ["id", "log_type", "trace_id", "user_id", "user_type", "username", "result", "user_ip", "user_agent",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
    };

    public static IServiceCollection AddSystemModule(this IServiceCollection services, CaptchaOptions captchaOptions)
    {
        services.AddSingleton(captchaOptions);
        services.AddSingleton(provider => provider.GetRequiredService<IOptions<JsonOptions>>().Value.JsonSerializerOptions);
        services.AddSingleton<TenantRepository>();
        services.AddSingleton<TenantService>();
        services.AddSingleton<ITenantService>(provider => provider.GetRequiredService<TenantService>());
        services.AddSingleton<AdminUserRepository>();
        services.AddSingleton<AdminUserService>();
        services.AddSingleton<PermissionRepository>();
        services.AddSingleton<PermissionService>();
        services.AddSingleton<LoginLogService>();
        services.AddSingleton<OAuth2ClientService>();
        services.AddSingleton<OAuth2TokenRepository>();
        services.AddSingleton<OAuth2TokenService>();
        services.AddSingleton<IAuthService, AuthService>();
        services.AddSingleton<ISecurityBackend, SystemSecurityBackend>();
        return services;
    }
}
