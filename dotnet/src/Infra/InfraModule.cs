using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.ApiLog;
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
    /// 本阶段用到的表与列，启动时只读检查。
    /// </summary>
    public static IReadOnlyDictionary<string, string[]> RequiredColumns { get; } = new Dictionary<string, string[]>
    {
        ["infra_config"] = ["id", "category", "type", "name", "config_key", "value", "visible", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"],
        ["infra_api_access_log"] = ["id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
            "request_params", "response_body", "user_ip", "user_agent", "operate_module", "operate_name", "operate_type", "begin_time",
            "end_time", "duration", "result_code", "result_msg", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["infra_api_error_log"] = ["id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
            "request_params", "user_ip", "user_agent", "exception_time", "exception_name", "exception_message",
            "exception_root_cause_message", "exception_stack_trace", "exception_class_name", "exception_file_name",
            "exception_method_name", "exception_line_number", "process_status", "process_time", "process_user_id",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"],
        ["infra_file_config"] = ["id", "name", "storage", "remark", "master", "config", "creator", "create_time", "updater", "update_time",
            "deleted"],
        ["infra_file"] = ["id", "config_id", "name", "path", "url", "type", "size", "creator", "create_time", "updater", "update_time",
            "deleted"],
        ["infra_file_content"] = ["id", "config_id", "path", "content", "creator", "create_time", "updater", "update_time", "deleted"],
        ["infra_data_source_config"] = ["id", "name", "url", "username", "password", "creator", "create_time", "updater", "update_time",
            "deleted"],
        ["infra_codegen_table"] = ["id", "data_source_config_id", "scene", "table_name", "table_comment", "remark", "module_name",
            "business_name", "class_name", "class_comment", "author", "template_type", "front_type", "parent_menu_id", "master_table_id",
            "sub_join_column_id", "sub_join_many", "tree_parent_column_id", "tree_name_column_id", "creator", "create_time", "updater",
            "update_time", "deleted"],
        ["infra_codegen_column"] = ["id", "table_id", "column_name", "data_type", "column_comment", "nullable", "primary_key",
            "ordinal_position", "java_type", "java_field", "dict_type", "example", "create_operation", "update_operation", "list_operation",
            "list_operation_condition", "list_operation_result", "html_type", "creator", "create_time", "updater", "update_time", "deleted"],
        ["infra_job_log"] = ["id", "job_id", "handler_name", "handler_param", "execute_index", "begin_time", "end_time", "duration", "status",
            "result", "creator", "create_time", "updater", "update_time", "deleted"],
    };

    /// <param name="services">服务集合。</param>
    /// <param name="databaseUrl">本服务的 YUDAO_DATABASE_URL，数据源配置把它作为编号 0 的主库展示（不含密码）。</param>
    public static IServiceCollection AddInfraModule(this IServiceCollection services, string databaseUrl)
    {
        services.AddSingleton<ConfigService>();
        services.AddSingleton<IConfigService>(provider => provider.GetRequiredService<ConfigService>());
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
        return services;
    }
}
