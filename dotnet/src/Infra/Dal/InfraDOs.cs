using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.Infra.Dal;

/// <summary>
/// 参数配置 infra_config（Java @TenantIgnore 的 ConfigDO：表没有 tenant_id 列）。
/// </summary>
[SugarTable("infra_config")]
internal sealed class ConfigDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Category { get; set; } = "";

    public int Type { get; set; }

    public string Name { get; set; } = "";

    public string ConfigKey { get; set; } = "";

    public string Value { get; set; } = "";

    public bool Visible { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }
}

/// <summary>
/// 文件配置 infra_file_config（Java @TenantIgnore 的 FileConfigDO：表没有 tenant_id 列）。config 是带 <c>@class</c> 的配置 JSON，
/// 读出时由 FileClientConfigs 解析（对应 FileClientConfigTypeHandler）。
/// </summary>
[SugarTable("infra_file_config")]
internal sealed class FileConfigDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public int Storage { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public bool Master { get; set; }

    public string Config { get; set; } = "";
}

/// <summary>
/// 文件 infra_file（Java @TenantIgnore 的 FileDO）。
/// </summary>
[SugarTable("infra_file")]
internal sealed class FileDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long? ConfigId { get; set; }

    public string? Name { get; set; }

    public string Path { get; set; } = "";

    public string Url { get; set; } = "";

    public string? Type { get; set; }

    public long? Size { get; set; }
}

/// <summary>
/// 文件内容 infra_file_content（Java @TenantIgnore 的 FileContentDO，DB 存储器写入）。
/// </summary>
[SugarTable("infra_file_content")]
internal sealed class FileContentDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long ConfigId { get; set; }

    public string Path { get; set; } = "";

    public byte[] Content { get; set; } = [];
}

/// <summary>
/// API 访问日志 infra_api_access_log（Java ApiAccessLogDO，按租户）。creator、updater 写 SQL NULL，其余 null 列取默认值。
/// </summary>
[SugarTable("infra_api_access_log")]
internal sealed class ApiAccessLogDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string TraceId { get; set; } = "";

    public long UserId { get; set; }

    public int UserType { get; set; }

    public string ApplicationName { get; set; } = "";

    public string RequestMethod { get; set; } = "";

    public string RequestUrl { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? RequestParams { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ResponseBody { get; set; }

    public string UserIp { get; set; } = "";

    public string UserAgent { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? OperateModule { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? OperateName { get; set; }

    [SugarColumn(IsNullable = true)]
    public int? OperateType { get; set; }

    public DateTime BeginTime { get; set; }

    public DateTime EndTime { get; set; }

    public int Duration { get; set; }

    public int ResultCode { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? ResultMsg { get; set; }
}

/// <summary>
/// API 错误日志 infra_api_error_log（Java ApiErrorLogDO，按租户）。
/// </summary>
[SugarTable("infra_api_error_log")]
internal sealed class ApiErrorLogDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string TraceId { get; set; } = "";

    public long UserId { get; set; }

    public int UserType { get; set; }

    public string ApplicationName { get; set; } = "";

    public string RequestMethod { get; set; } = "";

    public string RequestUrl { get; set; } = "";

    public string RequestParams { get; set; } = "";

    public string UserIp { get; set; } = "";

    public string UserAgent { get; set; } = "";

    public DateTime ExceptionTime { get; set; }

    public string ExceptionName { get; set; } = "";

    public string ExceptionMessage { get; set; } = "";

    public string ExceptionRootCauseMessage { get; set; } = "";

    public string ExceptionStackTrace { get; set; } = "";

    public string ExceptionClassName { get; set; } = "";

    public string ExceptionFileName { get; set; } = "";

    public string ExceptionMethodName { get; set; } = "";

    public int ExceptionLineNumber { get; set; }

    public int ProcessStatus { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? ProcessTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public long? ProcessUserId { get; set; }
}

/// <summary>
/// 数据源配置 infra_data_source_config（Java @TenantIgnore 的 DataSourceConfigDO：表没有 tenant_id 列）。password 按
/// EncryptTypeHandler 加密存储（<see cref="Yudao.Framework.Db.FieldEncryptor"/>），读出后由服务解密。
/// </summary>
[SugarTable("infra_data_source_config")]
internal sealed class DataSourceConfigDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public string Url { get; set; } = "";

    public string Username { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Password { get; set; }
}

/// <summary>
/// 代码生成表定义 infra_codegen_table（Java @TenantIgnore 的 CodegenTableDO：表没有 tenant_id 列）。author 列 NOT NULL 且没有默认值，
/// 导入时登录用户没有昵称则写库失败（与 Java 相同）。
/// </summary>
[SugarTable("infra_codegen_table")]
internal sealed class CodegenTableDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long DataSourceConfigId { get; set; }

    public int Scene { get; set; }

    public string TableName { get; set; } = "";

    public string TableComment { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Remark { get; set; }

    public string ModuleName { get; set; } = "";

    public string BusinessName { get; set; } = "";

    public string ClassName { get; set; } = "";

    public string ClassComment { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? Author { get; set; }

    public int TemplateType { get; set; }

    public int FrontType { get; set; }

    public long? ParentMenuId { get; set; }

    public long? MasterTableId { get; set; }

    public long? SubJoinColumnId { get; set; }

    public bool? SubJoinMany { get; set; }

    public long? TreeParentColumnId { get; set; }

    public long? TreeNameColumnId { get; set; }
}

/// <summary>
/// 代码生成字段定义 infra_codegen_column（Java @TenantIgnore 的 CodegenColumnDO：表没有 tenant_id 列）。
/// </summary>
[SugarTable("infra_codegen_column")]
internal sealed class CodegenColumnDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long TableId { get; set; }

    public string ColumnName { get; set; } = "";

    public string DataType { get; set; } = "";

    public string ColumnComment { get; set; } = "";

    public bool Nullable { get; set; }

    public bool PrimaryKey { get; set; }

    public int OrdinalPosition { get; set; }

    public string JavaType { get; set; } = "";

    public string JavaField { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? DictType { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Example { get; set; }

    public bool CreateOperation { get; set; }

    public bool UpdateOperation { get; set; }

    public bool ListOperation { get; set; }

    public string ListOperationCondition { get; set; } = "";

    public bool ListOperationResult { get; set; }

    public string HtmlType { get; set; } = "";
}

/// <summary>
/// 定时任务日志 infra_job_log（Java JobLogDO，<c>@TenantIgnore</c>：表没有 tenant_id 列；PostgreSQL 主键取 infra_job_log_seq）。
/// </summary>
[SugarTable("infra_job_log")]
internal sealed class JobLogDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public long JobId { get; set; }

    public string HandlerName { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? HandlerParam { get; set; }

    public int ExecuteIndex { get; set; }

    public DateTime BeginTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public DateTime? EndTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public int? Duration { get; set; }

    public int Status { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Result { get; set; }
}
