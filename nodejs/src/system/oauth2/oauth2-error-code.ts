/**
 * OAuth2 开放接口用到的错误码（Java ErrorCodeConstants 的 OAuth2 客户端 1-002-020-003～006、授权 1-002-021、授权码 1-002-022）。
 * 数值与文案同 Java；合并进 `../enums/error-code.ts` 后可删除本文件（见接线清单）。
 */
import type { ErrorCode } from '../../framework/common/exception/service-exception.js';

export const OAuth2OpenErrorCodes = {
  OAUTH2_CLIENT_AUTHORIZED_GRANT_TYPE_NOT_EXISTS: { code: 1_002_020_003, msg: '不支持该授权类型' },
  OAUTH2_CLIENT_SCOPE_OVER: { code: 1_002_020_004, msg: '授权范围过大' },
  OAUTH2_CLIENT_REDIRECT_URI_NOT_MATCH: { code: 1_002_020_005, msg: '无效 redirect_uri: {}' },
  OAUTH2_CLIENT_CLIENT_SECRET_ERROR: { code: 1_002_020_006, msg: '无效 client_secret: {}' },

  OAUTH2_GRANT_CLIENT_ID_MISMATCH: { code: 1_002_021_000, msg: 'client_id 不匹配' },
  OAUTH2_GRANT_REDIRECT_URI_MISMATCH: { code: 1_002_021_001, msg: 'redirect_uri 不匹配' },
  OAUTH2_GRANT_STATE_MISMATCH: { code: 1_002_021_002, msg: 'state 不匹配' },

  OAUTH2_CODE_NOT_EXISTS: { code: 1_002_022_000, msg: 'code 不存在' },
  OAUTH2_CODE_EXPIRE: { code: 1_002_022_001, msg: 'code 已过期' },
} as const satisfies Record<string, ErrorCode>;
