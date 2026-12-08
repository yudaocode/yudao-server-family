using Yudao.Framework.Common;

namespace Yudao.Module.Infra.Enums;

/// <summary>
/// Infra 错误码，数值和文案与 Java <c>ErrorCodeConstants</c>（9be291b8）一致，只列出已用到的项。
/// </summary>
public static class ErrorCodeConstants
{
    // ========== 参数配置 1-001-000-000 ==========
    public static readonly ErrorCode ConfigNotExists = new(1_001_000_001, "参数配置不存在");
    public static readonly ErrorCode ConfigKeyDuplicate = new(1_001_000_002, "参数配置 key 重复");
    public static readonly ErrorCode ConfigCanNotDeleteSystemType = new(1_001_000_003, "不能删除类型为系统内置的参数配置");
    public static readonly ErrorCode ConfigGetValueErrorIfVisible = new(1_001_000_004, "获取参数配置失败，原因：不允许获取不可见配置");

    // ========== API 错误日志 1-001-002-000 ==========
    public static readonly ErrorCode ApiErrorLogNotFound = new(1_001_002_000, "API 错误日志不存在");
    public static readonly ErrorCode ApiErrorLogProcessed = new(1_001_002_001, "API 错误日志已处理");

    // ========= 文件相关 1-001-003-000 =================
    public static readonly ErrorCode FileNotExists = new(1_001_003_001, "文件不存在");
    public static readonly ErrorCode FileIsEmpty = new(1_001_003_002, "文件为空");
    public static readonly ErrorCode FilePathInvalid = new(1_001_003_003, "文件路径不正确");
    public static readonly ErrorCode FileTypeNotAllowed = new(1_001_003_004, "不支持的文件类型");

    // ========== 文件配置 1-001-006-000 ==========
    public static readonly ErrorCode FileConfigNotExists = new(1_001_006_000, "文件配置不存在");
    public static readonly ErrorCode FileConfigDeleteFailMaster = new(1_001_006_001, "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件");

    // ========== 数据源配置 1-001-007-000 ==========
    public static readonly ErrorCode DataSourceConfigNotExists = new(1_001_007_000, "数据源配置不存在");
    public static readonly ErrorCode DataSourceConfigNotOk = new(1_001_007_001, "数据源配置不正确，无法进行连接");
}

/// <summary>
/// Infra 用到的枚举值。
/// </summary>
public static class InfraEnums
{
    /// <summary>ConfigTypeEnum.SYSTEM：系统内置参数。</summary>
    public const int ConfigTypeSystem = 1;

    /// <summary>ConfigTypeEnum.CUSTOM：自定义参数。</summary>
    public const int ConfigTypeCustom = 2;

    /// <summary>ApiErrorLogProcessStatusEnum.INIT：未处理。</summary>
    public const int ApiErrorLogProcessInit = 0;

    /// <summary>FileStorageEnum.DB：数据库（infra_file_content）。</summary>
    public const int FileStorageDb = 1;

    /// <summary>FileStorageEnum.LOCAL：本地磁盘。</summary>
    public const int FileStorageLocal = 10;

    /// <summary>FileStorageEnum.FTP。</summary>
    public const int FileStorageFtp = 11;

    /// <summary>FileStorageEnum.SFTP。</summary>
    public const int FileStorageSftp = 12;

    /// <summary>FileStorageEnum.S3。</summary>
    public const int FileStorageS3 = 20;
}
