/**
 * System 模块错误码，数值与文案同 Java ErrorCodeConstants（yudao-module-system），只列出已用到的项。
 */
import type { ErrorCode } from '../framework/exception/service-exception.js';

export const ErrorCodes = {
  // ========== AUTH 模块 1-002-000-000 ==========
  AUTH_LOGIN_BAD_CREDENTIALS: { code: 1_002_000_000, msg: '登录失败，账号密码不正确' },
  AUTH_LOGIN_USER_DISABLED: { code: 1_002_000_001, msg: '登录失败，账号被禁用' },
  AUTH_LOGIN_CAPTCHA_CODE_ERROR: { code: 1_002_000_004, msg: '验证码不正确，原因：{}' },

  // ========== 租户信息 1-002-015-000 ==========
  TENANT_NOT_EXISTS: { code: 1_002_015_000, msg: '租户不存在' },
  TENANT_DISABLE: { code: 1_002_015_001, msg: '名字为【{}】的租户已被禁用' },
  TENANT_EXPIRE: { code: 1_002_015_002, msg: '名字为【{}】的租户已过期' },

  // ========== OAuth2 客户端 1-002-020-000 ==========
  OAUTH2_CLIENT_NOT_EXISTS: { code: 1_002_020_000, msg: 'OAuth2 客户端不存在' },
  OAUTH2_CLIENT_DISABLE: { code: 1_002_020_002, msg: 'OAuth2 客户端已禁用' },
} as const satisfies Record<string, ErrorCode>;
