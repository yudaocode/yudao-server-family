/**
 * Infra 模块错误码，数值与文案同 Java ErrorCodeConstants（yudao-module-infra），只列出已用到的项。
 */
import type { ErrorCode } from '../../framework/common/exception/service-exception.js';

export const ErrorCodes = {
  // ========== 参数配置 1-001-000-000 ==========
  CONFIG_NOT_EXISTS: { code: 1_001_000_001, msg: '参数配置不存在' },
  CONFIG_KEY_DUPLICATE: { code: 1_001_000_002, msg: '参数配置 key 重复' },
  CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE: { code: 1_001_000_003, msg: '不能删除类型为系统内置的参数配置' },
  CONFIG_GET_VALUE_ERROR_IF_VISIBLE: { code: 1_001_000_004, msg: '获取参数配置失败，原因：不允许获取不可见配置' },

  // ========== 定时任务 1-001-001-000 ==========
  JOB_NOT_EXISTS: { code: 1_001_001_000, msg: '定时任务不存在' },
  JOB_HANDLER_EXISTS: { code: 1_001_001_001, msg: '定时任务的处理器已经存在' },
  JOB_CHANGE_STATUS_INVALID: { code: 1_001_001_002, msg: '只允许修改为开启或者关闭状态' },
  JOB_CHANGE_STATUS_EQUALS: { code: 1_001_001_003, msg: '定时任务已经处于该状态，无需修改' },
  JOB_UPDATE_ONLY_NORMAL_STATUS: { code: 1_001_001_004, msg: '只有开启状态的任务，才可以修改' },
  JOB_CRON_EXPRESSION_VALID: { code: 1_001_001_005, msg: 'CRON 表达式不正确' },
  JOB_HANDLER_BEAN_NOT_EXISTS: { code: 1_001_001_006, msg: '定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写' },

  // ========== API 错误日志 1-001-002-000 ==========
  API_ERROR_LOG_NOT_FOUND: { code: 1_001_002_000, msg: 'API 错误日志不存在' },
  API_ERROR_LOG_PROCESSED: { code: 1_001_002_001, msg: 'API 错误日志已处理' },

  // ========== 代码生成器 1-001-004-000 ==========
  CODEGEN_TABLE_EXISTS: { code: 1_001_004_002, msg: '表定义已经存在' },
  CODEGEN_IMPORT_TABLE_NULL: { code: 1_001_004_001, msg: '导入的表不存在' },
  CODEGEN_IMPORT_COLUMNS_NULL: { code: 1_001_004_002, msg: '导入的字段不存在' },
  CODEGEN_TABLE_NOT_EXISTS: { code: 1_001_004_004, msg: '表定义不存在' },
  CODEGEN_COLUMN_NOT_EXISTS: { code: 1_001_004_005, msg: '字段义不存在' },
  CODEGEN_SYNC_NONE_CHANGE: { code: 1_001_004_007, msg: '同步失败，不存在改变' },
  CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL: { code: 1_001_004_008, msg: '数据库的表注释未填写' },
  CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL: { code: 1_001_004_009, msg: '数据库的表字段({})注释未填写' },
  CODEGEN_MASTER_TABLE_NOT_EXISTS: { code: 1_001_004_010, msg: '主表(id={})定义不存在，请检查' },
  CODEGEN_SUB_COLUMN_NOT_EXISTS: { code: 1_001_004_011, msg: '子表的字段(id={})不存在，请检查' },
  CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE: { code: 1_001_004_012, msg: '主表生成代码失败，原因：它没有子表' },
  CODEGEN_MASTER_TABLE_NAME_DUPLICATE: { code: 1_001_004_013, msg: '主子表规范化类名({})重复，请调整主表或子表类名' },
  CODEGEN_MASTER_TABLE_FIELD_DUPLICATE: { code: 1_001_004_014, msg: '主子表属性名({})重复，请调整主表字段、子表类名或关联关系' },

  // ========== 文件 1-001-003-000 ==========
  FILE_NOT_EXISTS: { code: 1_001_003_001, msg: '文件不存在' },
  FILE_IS_EMPTY: { code: 1_001_003_002, msg: '文件为空' },
  FILE_PATH_INVALID: { code: 1_001_003_003, msg: '文件路径不正确' },
  FILE_TYPE_NOT_ALLOWED: { code: 1_001_003_004, msg: '不支持的文件类型' },

  // ========== 文件配置 1-001-006-000 ==========
  FILE_CONFIG_NOT_EXISTS: { code: 1_001_006_000, msg: '文件配置不存在' },
  FILE_CONFIG_DELETE_FAIL_MASTER: { code: 1_001_006_001, msg: '该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件' },

  // ========== 数据源配置 1-001-007-000 ==========
  DATA_SOURCE_CONFIG_NOT_EXISTS: { code: 1_001_007_000, msg: '数据源配置不存在' },
  DATA_SOURCE_CONFIG_NOT_OK: { code: 1_001_007_001, msg: '数据源配置不正确，无法进行连接' },
} as const satisfies Record<string, ErrorCode>;
