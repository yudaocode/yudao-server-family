/**
 * Infra 模块错误码，数值与文案同 Java ErrorCodeConstants（yudao-module-infra），只列出已用到的项。
 */
import type { ErrorCode } from '../framework/exception/service-exception.js';

export const ErrorCodes = {
  // ========== 参数配置 1-001-000-000 ==========
  CONFIG_NOT_EXISTS: { code: 1_001_000_001, msg: '参数配置不存在' },
  CONFIG_KEY_DUPLICATE: { code: 1_001_000_002, msg: '参数配置 key 重复' },
  CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE: { code: 1_001_000_003, msg: '不能删除类型为系统内置的参数配置' },
  CONFIG_GET_VALUE_ERROR_IF_VISIBLE: { code: 1_001_000_004, msg: '获取参数配置失败，原因：不允许获取不可见配置' },

  // ========== API 错误日志 1-001-002-000 ==========
  API_ERROR_LOG_NOT_FOUND: { code: 1_001_002_000, msg: 'API 错误日志不存在' },
  API_ERROR_LOG_PROCESSED: { code: 1_001_002_001, msg: 'API 错误日志已处理' },
} as const satisfies Record<string, ErrorCode>;
