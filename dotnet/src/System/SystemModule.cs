using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Security;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Dept;
using Yudao.Module.System.Dict;
using Yudao.Module.System.Logger;
using Yudao.Module.System.Mail;
using Yudao.Module.System.Notice;
using Yudao.Module.System.Notify;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Security;
using Yudao.Module.System.Sms;
using Yudao.Module.System.Social;
using Yudao.Module.System.Social.Provider;
using Yudao.Module.System.Tenant;
using Yudao.Module.System.User;
using StackExchange.Redis;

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
        ["system_users"] = ["id", "username", "password", "nickname", "remark", "dept_id", "post_ids", "email", "mobile", "sex", "avatar",
            "status", "login_ip", "login_date", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_user_post"] = ["id", "user_id", "post_id", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_oauth2_code"] = ["id", "user_id", "user_type", "code", "updater", "update_time", "deleted", "tenant_id"],
        ["system_tenant"] = ["id", "name", "contact_user_id", "contact_name", "contact_mobile", "status", "websites", "package_id", "expire_time",
            "account_count", "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_oauth2_client"] = ["id", "client_id", "secret", "name", "logo", "description", "status", "access_token_validity_seconds",
            "refresh_token_validity_seconds", "redirect_uris", "authorized_grant_types", "scopes", "auto_approve_scopes", "authorities",
            "resource_ids", "additional_information", "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_oauth2_access_token"] = ["id", "user_id", "user_type", "user_info", "access_token", "refresh_token", "client_id", "scopes",
            "expires_time", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_oauth2_refresh_token"] = ["id", "user_id", "refresh_token", "user_type", "client_id", "scopes", "expires_time",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_role"] = ["id", "name", "code", "sort", "data_scope", "data_scope_dept_ids", "status", "type", "remark",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_operate_log"] = ["id", "trace_id", "user_id", "user_type", "type", "sub_type", "biz_id", "action", "extra",
            "request_method", "request_url", "user_ip", "user_agent", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_menu"] = ["id", "name", "permission", "type", "sort", "parent_id", "path", "icon", "component", "component_name",
            "status", "visible", "keep_alive", "always_show", "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_user_role"] = ["id", "user_id", "role_id", "deleted", "tenant_id"],
        ["system_role_menu"] = ["id", "role_id", "menu_id", "deleted", "tenant_id"],
        ["system_login_log"] = ["id", "log_type", "trace_id", "user_id", "user_type", "username", "result", "user_ip", "user_agent",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_dept"] = ["id", "name", "parent_id", "sort", "leader_user_id", "phone", "email", "status",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_post"] = ["id", "code", "name", "sort", "status", "remark", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_dict_type"] = ["id", "name", "type", "status", "remark", "creator", "create_time", "updater", "update_time", "deleted", "deleted_time"],
        ["system_dict_data"] = ["id", "sort", "label", "value", "dict_type", "status", "color_type", "css_class", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_tenant_package"] = ["id", "name", "status", "remark", "menu_ids", "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_notice"] = ["id", "title", "content", "type", "status", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_notify_template"] = ["id", "name", "code", "type", "nickname", "content", "params", "status", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_notify_message"] = ["id", "user_id", "user_type", "template_id", "template_code", "template_type", "template_nickname",
            "template_content", "template_params", "read_status", "read_time", "creator", "create_time", "updater", "update_time", "deleted",
            "tenant_id"],
        ["system_social_client"] = ["id", "name", "social_type", "user_type", "client_id", "client_secret", "agent_id", "public_key", "status",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_social_user"] = ["id", "type", "openid", "token", "raw_token_info", "nickname", "avatar", "raw_user_info", "code", "state",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_social_user_bind"] = ["id", "user_id", "user_type", "social_type", "social_user_id",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_sms_channel"] = ["id", "signature", "code", "status", "remark", "api_key", "api_secret", "callback_url",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_sms_template"] = ["id", "type", "status", "code", "name", "content", "params", "remark", "api_template_id", "channel_id",
            "channel_code", "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_sms_log"] = ["id", "channel_id", "channel_code", "template_id", "template_code", "template_type", "template_content",
            "template_params", "api_template_id", "mobile", "user_id", "user_type", "send_status", "send_time", "api_send_code", "api_send_msg",
            "api_request_id", "api_serial_no", "receive_status", "receive_time", "api_receive_code", "api_receive_msg",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_sms_code"] = ["id", "mobile", "code", "create_ip", "scene", "today_index", "used", "used_time", "used_ip",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["system_mail_account"] = ["id", "mail", "username", "password", "host", "port", "ssl_enable", "starttls_enable", "timeout",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_mail_template"] = ["id", "name", "code", "account_id", "nickname", "title", "content", "params", "status", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["system_mail_log"] = ["id", "user_id", "user_type", "to_mails", "cc_mails", "bcc_mails", "account_id", "from_mail", "template_id",
            "template_code", "template_nickname", "template_title", "template_content", "template_params", "send_status", "send_time",
            "send_message_id", "send_exception", "creator", "create_time", "updater", "update_time", "deleted"],
    };

    public static IServiceCollection AddSystemModule(this IServiceCollection services, CaptchaOptions captchaOptions, SocialOptions socialOptions,
        SmsCodeOptions? smsCodeOptions = null)
    {
        var smsCode = smsCodeOptions ?? new SmsCodeOptions();
        smsCode.Validate();
        services.AddSingleton(captchaOptions);
        services.AddSingleton(socialOptions);
        services.AddSingleton(provider => provider.GetRequiredService<IOptions<JsonOptions>>().Value.JsonSerializerOptions);
        services.AddSingleton<TenantRepository>();
        services.AddSingleton<TenantService>();
        services.AddSingleton<ITenantService>(provider => provider.GetRequiredService<TenantService>());
        services.AddSingleton<AdminUserRepository>();
        services.AddSingleton<AdminUserService>();
        services.AddSingleton<DeptRepository>();
        services.AddSingleton<DeptService>();
        services.AddSingleton<IDeptService>(provider => provider.GetRequiredService<DeptService>());
        services.AddSingleton<PostRepository>();
        services.AddSingleton<PostService>();
        services.AddSingleton<IPostService>(provider => provider.GetRequiredService<PostService>());
        services.AddSingleton<DictTypeService>();
        services.AddSingleton<IDictTypeService>(provider => provider.GetRequiredService<DictTypeService>());
        services.AddSingleton<DictDataService>();
        services.AddSingleton<IDictDataService>(provider => provider.GetRequiredService<DictDataService>());
        services.AddSingleton<PermissionRepository>();
        services.AddSingleton<PermissionService>();
        services.AddSingleton<MenuService>();
        services.AddSingleton<IMenuService>(provider => provider.GetRequiredService<MenuService>());
        services.AddSingleton<RoleService>();
        services.AddSingleton<IRoleService>(provider => provider.GetRequiredService<RoleService>());
        services.AddSingleton<PermissionAssignService>();
        services.AddSingleton<IPermissionAssignService>(provider => provider.GetRequiredService<PermissionAssignService>());
        services.AddSingleton<OperateLogService>();
        services.AddSingleton<IOperateLogService>(provider => provider.GetRequiredService<OperateLogService>());
        services.AddSingleton<IOperateLogWriter>(provider => provider.GetRequiredService<OperateLogService>());
        services.AddSingleton<OperateLogDispatcher>();
        services.AddSingleton<Framework.Dict.IDictDataValueSource, DictDataValueSource>();
        services.AddSingleton<UserService>();
        services.AddSingleton<IUserService>(provider => provider.GetRequiredService<UserService>());
        services.AddSingleton<TenantManageService>();
        services.AddSingleton<ITenantManageService>(provider => provider.GetRequiredService<TenantManageService>());
        services.AddSingleton<ITenantPackageService>(provider => provider.GetRequiredService<TenantManageService>());
        services.AddSingleton<LoginLogService>();
        services.AddSingleton<ILoginLogService>(provider => provider.GetRequiredService<LoginLogService>());
        services.AddSingleton<OAuth2ClientService>();
        services.AddSingleton<IOAuth2ClientService>(provider => provider.GetRequiredService<OAuth2ClientService>());
        services.AddSingleton<OAuth2TokenRepository>();
        services.AddSingleton<OAuth2TokenService>();
        services.AddSingleton<IOAuth2TokenService>(provider => provider.GetRequiredService<OAuth2TokenService>());
        services.AddSingleton(provider => new SocialPlatformClient(null, socialOptions.ApiBaseOverride,
            new RedisSocialStateStore(provider.GetRequiredService<IConnectionMultiplexer>()),
            provider.GetRequiredService<ILoggerFactory>().CreateLogger<SocialPlatformClient>()));
        services.AddSingleton<SocialService>();
        services.AddSingleton<ISocialClientService>(provider => provider.GetRequiredService<SocialService>());
        services.AddSingleton<ISocialUserService>(provider => provider.GetRequiredService<SocialService>());
        services.AddSingleton<IAuthService, AuthService>();
        services.AddSingleton<ISecurityBackend, SystemSecurityBackend>();
        services.AddSingleton<NoticeRepository>();
        services.AddSingleton<INoticeService, NoticeService>();
        services.AddSingleton<NotifyTemplateRepository>();
        services.AddSingleton<INotifyTemplateService, NotifyTemplateService>();
        services.AddSingleton<NotifyMessageRepository>();
        services.AddSingleton<INotifyMessageService, NotifyMessageService>();
        services.AddSingleton(smsCode);
        services.AddSingleton(provider => new SmsClientOptions(provider.GetRequiredService<AppClock>().TimeZone));
        services.AddSingleton<SmsRepository>();
        services.AddSingleton<SmsSendQueue>();
        services.AddHostedService(provider => provider.GetRequiredService<SmsSendQueue>());
        services.AddSingleton<SmsService>();
        services.AddSingleton<ISmsService>(provider => provider.GetRequiredService<SmsService>());
        services.AddSingleton<SmsCodeService>();
        // 测试可先注册带测试根证书的 MailSmtpOptions
        services.TryAddSingleton(new MailSmtpOptions());
        services.AddSingleton<MailRepository>();
        services.AddSingleton<MailSendQueue>();
        services.AddHostedService(provider => provider.GetRequiredService<MailSendQueue>());
        services.AddSingleton<MailService>();
        services.AddSingleton<IMailService>(provider => provider.GetRequiredService<MailService>());
        return services;
    }
}
