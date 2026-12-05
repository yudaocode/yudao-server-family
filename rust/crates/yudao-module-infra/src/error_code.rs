//! Infra 模块错误码，数值与文案对应 Java `module.infra.enums.ErrorCodeConstants`（基线 9be291b8），只列出已用到的项。

use yudao_framework::ErrorCode;

pub(crate) const CONFIG_NOT_EXISTS: ErrorCode = ErrorCode::new(1_001_000_001, "参数配置不存在");
pub(crate) const CONFIG_KEY_DUPLICATE: ErrorCode =
    ErrorCode::new(1_001_000_002, "参数配置 key 重复");
pub(crate) const CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE: ErrorCode =
    ErrorCode::new(1_001_000_003, "不能删除类型为系统内置的参数配置");
pub(crate) const CONFIG_GET_VALUE_ERROR_IF_VISIBLE: ErrorCode = ErrorCode::new(
    1_001_000_004,
    "获取参数配置失败，原因：不允许获取不可见配置",
);
pub(crate) const API_ERROR_LOG_NOT_FOUND: ErrorCode =
    ErrorCode::new(1_001_002_000, "API 错误日志不存在");
pub(crate) const API_ERROR_LOG_PROCESSED: ErrorCode =
    ErrorCode::new(1_001_002_001, "API 错误日志已处理");
pub(crate) const FILE_NOT_EXISTS: ErrorCode = ErrorCode::new(1_001_003_001, "文件不存在");
pub(crate) const FILE_IS_EMPTY: ErrorCode = ErrorCode::new(1_001_003_002, "文件为空");
pub(crate) const FILE_PATH_INVALID: ErrorCode = ErrorCode::new(1_001_003_003, "文件路径不正确");
pub(crate) const FILE_TYPE_NOT_ALLOWED: ErrorCode =
    ErrorCode::new(1_001_003_004, "不支持的文件类型");
pub(crate) const FILE_CONFIG_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_006_000, "文件配置不存在");
pub(crate) const FILE_CONFIG_DELETE_FAIL_MASTER: ErrorCode = ErrorCode::new(
    1_001_006_001,
    "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件",
);

// ========== 定时任务 1-001-001-000 ==========
pub(crate) const JOB_NOT_EXISTS: ErrorCode = ErrorCode::new(1_001_001_000, "定时任务不存在");
pub(crate) const JOB_HANDLER_EXISTS: ErrorCode =
    ErrorCode::new(1_001_001_001, "定时任务的处理器已经存在");
pub(crate) const JOB_CHANGE_STATUS_INVALID: ErrorCode =
    ErrorCode::new(1_001_001_002, "只允许修改为开启或者关闭状态");
pub(crate) const JOB_CHANGE_STATUS_EQUALS: ErrorCode =
    ErrorCode::new(1_001_001_003, "定时任务已经处于该状态，无需修改");
pub(crate) const JOB_UPDATE_ONLY_NORMAL_STATUS: ErrorCode =
    ErrorCode::new(1_001_001_004, "只有开启状态的任务，才可以修改");
pub(crate) const JOB_CRON_EXPRESSION_VALID: ErrorCode =
    ErrorCode::new(1_001_001_005, "CRON 表达式不正确");
pub(crate) const JOB_HANDLER_BEAN_NOT_EXISTS: ErrorCode = ErrorCode::new(
    1_001_001_006,
    "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写",
);

// ========== 代码生成 1-001-004-000 ==========
// Java 里 CODEGEN_TABLE_EXISTS 与 CODEGEN_IMPORT_COLUMNS_NULL 共用 1_001_004_002，原样保留。
pub(crate) const CODEGEN_IMPORT_TABLE_NULL: ErrorCode =
    ErrorCode::new(1_001_004_001, "导入的表不存在");
pub(crate) const CODEGEN_TABLE_EXISTS: ErrorCode = ErrorCode::new(1_001_004_002, "表定义已经存在");
pub(crate) const CODEGEN_IMPORT_COLUMNS_NULL: ErrorCode =
    ErrorCode::new(1_001_004_002, "导入的字段不存在");
pub(crate) const CODEGEN_TABLE_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_004_004, "表定义不存在");
pub(crate) const CODEGEN_COLUMN_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_004_005, "字段义不存在");
pub(crate) const CODEGEN_SYNC_NONE_CHANGE: ErrorCode =
    ErrorCode::new(1_001_004_007, "同步失败，不存在改变");
pub(crate) const CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL: ErrorCode =
    ErrorCode::new(1_001_004_008, "数据库的表注释未填写");
pub(crate) const CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL: ErrorCode =
    ErrorCode::new(1_001_004_009, "数据库的表字段({})注释未填写");
pub(crate) const CODEGEN_MASTER_TABLE_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_004_010, "主表(id={})定义不存在，请检查");
pub(crate) const CODEGEN_SUB_COLUMN_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_004_011, "子表的字段(id={})不存在，请检查");
pub(crate) const CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE: ErrorCode =
    ErrorCode::new(1_001_004_012, "主表生成代码失败，原因：它没有子表");
pub(crate) const CODEGEN_MASTER_TABLE_NAME_DUPLICATE: ErrorCode = ErrorCode::new(
    1_001_004_013,
    "主子表规范化类名({})重复，请调整主表或子表类名",
);
pub(crate) const CODEGEN_MASTER_TABLE_FIELD_DUPLICATE: ErrorCode = ErrorCode::new(
    1_001_004_014,
    "主子表属性名({})重复，请调整主表字段、子表类名或关联关系",
);

// ========== 数据源配置 1-001-007-000 ==========
pub(crate) const DATA_SOURCE_CONFIG_NOT_EXISTS: ErrorCode =
    ErrorCode::new(1_001_007_000, "数据源配置不存在");
pub(crate) const DATA_SOURCE_CONFIG_NOT_OK: ErrorCode =
    ErrorCode::new(1_001_007_001, "数据源配置不正确，无法进行连接");
