using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Excel;
using Yudao.Framework.Job;
using Yudao.Framework.WebSocket;
using Yudao.Module.Infra.Api;
using Yudao.Module.Infra.Codegen;
using Yudao.Module.Infra.Config;
using Yudao.Module.Infra.DataSource;
using Yudao.Module.Infra.File;
using Yudao.Module.Infra.File.Client;
using Yudao.Module.Infra.Job;
using Yudao.Module.Infra.Logger;
using Yudao.Module.Infra.Redis;
using Yudao.Module.Infra.WebSocket;

namespace Yudao.Module.Infra;

/// <summary>
/// Infra 模块的服务注册与启动检查。Controller 由 Server 以 ApplicationPart 加入 MVC。
/// </summary>
public static class InfraModule
{
    /// <summary>
    /// 本模块用到的表与列，按领域在各目录的 <c>*Tables</c> 维护，这里汇总；启动时只读检查，表名重复时启动即报错。
    /// </summary>
    public static IReadOnlyDictionary<string, string[]> RequiredColumns { get; } = new[]
    {
        ConfigTables.RequiredColumns,
        LoggerTables.RequiredColumns,
        FileTables.RequiredColumns,
        DataSourceTables.RequiredColumns,
        CodegenTables.RequiredColumns,
        JobTables.RequiredColumns,
    }.SelectMany(tables => tables).ToDictionary();

    /// <param name="services">服务集合。</param>
    /// <param name="databaseUrl">本服务的 YUDAO_DATABASE_URL，数据源配置把它作为编号 0 的主库展示（不含密码）。</param>
    public static IServiceCollection AddInfraModule(this IServiceCollection services, string databaseUrl)
    {
        // 导出的 ExcelExporter、DictConverter（TryAdd，System 模块也会登记）；字典数据来源 IDictDataSource 由 System 模块实现
        services.AddExcel();
        services.AddSingleton<ConfigService>();
        services.AddSingleton<IConfigService>(provider => provider.GetRequiredService<ConfigService>());
        services.AddSingleton<IConfigApi, ConfigApi>();
        services.AddSingleton<ApiLogService>();
        services.AddSingleton<IApiLogWriter>(provider => provider.GetRequiredService<ApiLogService>());
        services.AddSingleton<IApiAccessLogService>(provider => provider.GetRequiredService<ApiLogService>());
        services.AddSingleton<IApiErrorLogService>(provider => provider.GetRequiredService<ApiLogService>());
        services.AddSingleton<FileClientFactory>();
        services.AddSingleton<FileConfigService>();
        services.AddSingleton<IFileConfigService>(provider => provider.GetRequiredService<FileConfigService>());
        services.AddSingleton<FileService>();
        services.AddSingleton<IFileService>(provider => provider.GetRequiredService<FileService>());
        services.AddSingleton<IWebSocketSenderApi, WebSocketSenderApi>();
        services.AddSingleton<ISseSenderApi, SseSenderApi>();
        services.AddSingleton<IWebSocketMessageListener, DemoWebSocketMessageListener>();
        services.AddSingleton<IRedisMonitorService, RedisMonitorService>();
        services.AddSingleton(MasterDataSource.FromDatabaseUrl(databaseUrl));
        services.AddSingleton<DataSourceConfigService>();
        services.AddSingleton<IDataSourceConfigService>(provider => provider.GetRequiredService<DataSourceConfigService>());
        services.AddSingleton<ICodegenService, CodegenService>();
        services.AddSingleton<IJobLogService, JobLogService>();
        // 定时任务：调度器（本地模式）按已登记的处理器（Infra 的三个清理任务、System 的 TokenCleanJob、DemoJob）建立，启动与停机见 JobSchedulerHostedService
        services.AddSingleton<JobLogFrameworkService>();
        services.AddSingleton<IJobLogSink>(provider => provider.GetRequiredService<JobLogFrameworkService>());
        AddCleanJob(services, "jobLogCleanJob", "定时任务日志", "infra_job_log");
        AddCleanJob(services, "accessLogCleanJob", "访问日志", "infra_api_access_log");
        AddCleanJob(services, "errorLogCleanJob", "错误日志", "infra_api_error_log");
        services.AddSingleton(provider => new JobScheduler(provider.GetServices<IJobHandler>(), provider.GetRequiredService<IJobLogSink>(),
            provider.GetRequiredService<AppClock>().TimeZone, provider.GetRequiredService<ILogger<JobScheduler>>()));
        services.AddSingleton<JobService>();
        services.AddSingleton<IJobService>(provider => provider.GetRequiredService<JobService>());
        services.AddHostedService<JobSchedulerHostedService>();
        return services;
    }

    private static void AddCleanJob(IServiceCollection services, string name, string label, string table) =>
        services.AddSingleton<IJobHandler>(provider => new CleanJobHandler(name, label, table, provider.GetRequiredService<DbFactory>(),
            provider.GetRequiredService<AppClock>(), provider.GetRequiredService<ILogger<CleanJobHandler>>()));
}
