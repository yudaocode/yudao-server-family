"""Infra 错误码，数值和文案与 Java ErrorCodeConstants 一致（本阶段用到的部分），以及枚举取值。"""

from __future__ import annotations

from app.framework.common.exception import ErrorCode

# ========== 参数配置 1-001-000-000 ==========
CONFIG_NOT_EXISTS = ErrorCode(1_001_000_001, "参数配置不存在")
CONFIG_KEY_DUPLICATE = ErrorCode(1_001_000_002, "参数配置 key 重复")
CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE = ErrorCode(1_001_000_003, "不能删除类型为系统内置的参数配置")
CONFIG_GET_VALUE_ERROR_IF_VISIBLE = ErrorCode(1_001_000_004, "获取参数配置失败，原因：不允许获取不可见配置")

# ========== API 错误日志 1-001-002-000 ==========
API_ERROR_LOG_NOT_FOUND = ErrorCode(1_001_002_000, "API 错误日志不存在")
API_ERROR_LOG_PROCESSED = ErrorCode(1_001_002_001, "API 错误日志已处理")

# ========== 代码生成 1-001-004-000 ==========
CODEGEN_IMPORT_TABLE_NULL = ErrorCode(1_001_004_001, "导入的表不存在")
CODEGEN_TABLE_EXISTS = ErrorCode(1_001_004_002, "表定义已经存在")
CODEGEN_IMPORT_COLUMNS_NULL = ErrorCode(1_001_004_002, "导入的字段不存在")
CODEGEN_TABLE_NOT_EXISTS = ErrorCode(1_001_004_004, "表定义不存在")
CODEGEN_COLUMN_NOT_EXISTS = ErrorCode(1_001_004_005, "字段义不存在")
CODEGEN_SYNC_NONE_CHANGE = ErrorCode(1_001_004_007, "同步失败，不存在改变")
CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL = ErrorCode(1_001_004_008, "数据库的表注释未填写")
CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL = ErrorCode(1_001_004_009, "数据库的表字段({})注释未填写")
CODEGEN_MASTER_TABLE_NOT_EXISTS = ErrorCode(1_001_004_010, "主表(id={})定义不存在，请检查")
CODEGEN_SUB_COLUMN_NOT_EXISTS = ErrorCode(1_001_004_011, "子表的字段(id={})不存在，请检查")
CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE = ErrorCode(1_001_004_012, "主表生成代码失败，原因：它没有子表")
CODEGEN_MASTER_TABLE_NAME_DUPLICATE = ErrorCode(1_001_004_013, "主子表规范化类名({})重复，请调整主表或子表类名")
CODEGEN_MASTER_TABLE_FIELD_DUPLICATE = ErrorCode(
    1_001_004_014, "主子表属性名({})重复，请调整主表字段、子表类名或关联关系"
)

# ========== 文件 1-001-003-000 ==========
FILE_NOT_EXISTS = ErrorCode(1_001_003_001, "文件不存在")
FILE_IS_EMPTY = ErrorCode(1_001_003_002, "文件为空")
FILE_PATH_INVALID = ErrorCode(1_001_003_003, "文件路径不正确")
FILE_TYPE_NOT_ALLOWED = ErrorCode(1_001_003_004, "不支持的文件类型")

# ========== 文件配置 1-001-006-000 ==========
FILE_CONFIG_NOT_EXISTS = ErrorCode(1_001_006_000, "文件配置不存在")
FILE_CONFIG_DELETE_FAIL_MASTER = ErrorCode(
    1_001_006_001, "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件"
)

# ========== 数据源配置 1-001-007-000 ==========
DATA_SOURCE_CONFIG_NOT_EXISTS = ErrorCode(1_001_007_000, "数据源配置不存在")
DATA_SOURCE_CONFIG_NOT_OK = ErrorCode(1_001_007_001, "数据源配置不正确，无法进行连接")

# ApiErrorLogProcessStatusEnum：未处理
API_ERROR_LOG_PROCESS_INIT = 0

# ConfigTypeEnum
CONFIG_TYPE_SYSTEM = 1
CONFIG_TYPE_CUSTOM = 2

# FileStorageEnum
FILE_STORAGE_DB = 1
FILE_STORAGE_LOCAL = 10
FILE_STORAGE_FTP = 11
FILE_STORAGE_SFTP = 12
FILE_STORAGE_S3 = 20
