import { describe, expect, it } from 'vitest';

import { exception, GlobalErrorCodes, ServiceException } from '../common/exception/service-exception.js';
import { type ConnectionCredential, type ConnectionUser, isValidClientId, recheckCredential } from './connection-user.js';
import type { SecurityBackend } from './security-backend.js';

function user(id: bigint, tenantId = 1n): ConnectionUser {
  return { id, userType: 2, tenantId, expiresTime: new Date(Date.now() + 3_600_000) };
}

function credential(check: () => Promise<ConnectionUser>): ConnectionCredential {
  return { token: 't', backend: { checkAccessToken: check } as unknown as SecurityBackend };
}

describe('长连接的客户端编号与凭据复核', () => {
  it('clientId 只接受 1-64 位字母、数字、下划线与中划线', () => {
    expect(isValidClientId('a-B_9')).toBe(true);
    expect(isValidClientId('x'.repeat(64))).toBe(true);
    for (const bad of [null, '', 'x'.repeat(65), 'a b', 'a.b', '中文', 'a\n']) {
      expect(isValidClientId(bad), String(bad)).toBe(false);
    }
  });

  it('凭据复核：同一用户有效；业务异常与换了用户失效；其它错误未知', async () => {
    const owner = user(1n);
    expect(await recheckCredential(owner, credential(() => Promise.resolve(owner)))).toBe('valid');
    expect(await recheckCredential(owner, credential(() => Promise.resolve(user(2n))))).toBe('invalid');
    expect(await recheckCredential(owner, credential(() => Promise.resolve(user(1n, 2n))))).toBe('invalid');
    expect(await recheckCredential(owner, credential(() => Promise.reject(exception(GlobalErrorCodes.UNAUTHORIZED))))).toBe('invalid');
    expect(await recheckCredential(owner, credential(() => Promise.reject(new Error('redis down'))))).toBe('unknown');
    expect(exception(GlobalErrorCodes.UNAUTHORIZED)).toBeInstanceOf(ServiceException);
  });
});
