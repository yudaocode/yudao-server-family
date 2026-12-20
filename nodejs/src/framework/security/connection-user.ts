/**
 * 长连接（WebSocket、SSE）共用的认证部分：客户端编号格式、连接上记住的登录用户与凭据复核。
 */
import { ServiceException } from '../common/exception/service-exception.js';
import type { LoginUser } from './login-user.js';
import type { SecurityBackend } from './security-backend.js';

/** WebSocketFrameworkUtils#isValidClientId、SseController.CLIENT_ID_REGEX：1-64 位字母、数字、下划线、中划线。 */
const CLIENT_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;

export function isValidClientId(clientId: string | null): clientId is string {
  return clientId !== null && CLIENT_ID_PATTERN.test(clientId);
}

/** 连接上记住的登录用户（握手时的 LoginUser；切换租户不影响连接的租户，同 Java 取 LoginUser#getTenantId）。 */
export interface ConnectionUser {
  readonly id: bigint;
  readonly userType: number;
  readonly tenantId: bigint;
  readonly expiresTime: Date;
}

export function connectionUserOf(user: LoginUser): ConnectionUser {
  return { id: user.id, userType: user.userType, tenantId: user.tenantId, expiresTime: user.expiresTime };
}

/** 连接的凭据：握手时的令牌（访问令牌或刷新令牌）与校验它的后端，用于定期复核。 */
export interface ConnectionCredential {
  readonly token: string;
  readonly backend: SecurityBackend;
}

/** 凭据复核的结论：有效、失效（令牌不存在、过期、已登出或用户被禁用）、未知（数据库或 Redis 故障）。 */
export type CredentialStatus = 'valid' | 'invalid' | 'unknown';

/**
 * 复核连接的凭据（Java 没有这一步：WebSocket 只在握手时校验，SSE 只在心跳时比较握手时的过期时间）。
 * 令牌查不到或已过期时 checkAccessToken 抛 ServiceException，按失效处理；令牌仍有效但属于别的用户（不会发生，防御）
 * 同样失效；其它错误按未知处理，由调用方保留连接、只记警告。
 */
export async function recheckCredential(user: ConnectionUser, credential: ConnectionCredential): Promise<CredentialStatus> {
  try {
    const current = await credential.backend.checkAccessToken(credential.token);
    const same = current.id === user.id && current.userType === user.userType && current.tenantId === user.tenantId;
    return same ? 'valid' : 'invalid';
  } catch (error) {
    return error instanceof ServiceException ? 'invalid' : 'unknown';
  }
}
