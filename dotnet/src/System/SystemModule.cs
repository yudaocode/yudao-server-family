using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Excel;
using Yudao.Framework.Job;
using Yudao.Framework.Mq;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Security;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Dept;
using Yudao.Module.System.Dict;
using Yudao.Module.System.Job;
using Yudao.Module.System.Logger;
using Yudao.Module.System.Mail;
using Yudao.Module.System.Notice;
using Yudao.Module.System.Notify;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Permission.Grant;
using Yudao.Module.System.Permission.Menu;
using Yudao.Module.System.Permission.Role;
using Yudao.Module.System.Post;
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
    /// 本模块用到的表与列，按领域在各目录的 <c>*Tables</c> 维护，这里汇总；启动时只读检查，表名重复时启动即报错。
    /// </summary>
    public static IReadOnlyDictionary<string, string[]> RequiredColumns { get; } = new[]
    {
        TenantTables.RequiredColumns,
        UserTables.RequiredColumns,
        DeptTables.RequiredColumns,
        PostTables.RequiredColumns,
        PermissionTables.RequiredColumns,
        DictTables.RequiredColumns,
        OAuth2Tables.RequiredColumns,
        LoggerTables.RequiredColumns,
        NoticeTables.RequiredColumns,
        NotifyTables.RequiredColumns,
        SocialTables.RequiredColumns,
        SmsTables.RequiredColumns,
        MailTables.RequiredColumns,
    }.SelectMany(tables => tables).ToDictionary();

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
        services.AddScoped<Framework.Excel.IDictDataSource, ExcelDictDataSource>();
        services.AddExcel();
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
        services.AddSingleton<AuthQrcodeService>();
        services.AddSingleton<AuthService>();
        services.AddSingleton<IAuthService>(provider => provider.GetRequiredService<AuthService>());
        services.AddSingleton<IOAuth2OpenService, OAuth2OpenService>();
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
        services.AddSingleton<MailSendConsumer>();
        services.AddSingleton(provider => new LocalEvent<MailSendMessage>(provider.GetRequiredService<MailSendConsumer>().Handle));
        services.AddSingleton<MailService>();
        services.AddSingleton<IMailService>(provider => provider.GetRequiredService<MailService>());
        // 定时任务的处理器（Java module/system/job）：由 Infra 的调度器按名字调用
        services.AddSingleton<TokenCleanRepository>();
        services.AddSingleton<IJobHandler, TokenCleanJob>();
        services.AddSingleton<DemoJobRepository>();
        services.AddSingleton<IJobHandler, DemoJob>();
        return services;
    }
}
