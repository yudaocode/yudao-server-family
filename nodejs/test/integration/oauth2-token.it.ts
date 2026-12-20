/**
 * 令牌服务在真库与真 Redis 上的语义：UUID 令牌、Redis 缓存格式与 TTL、刷新与登出只作用于所属租户、
 * 停用用户不能刷新、并发登出只有一个请求删除成功。
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { ServiceException } from '../../src/framework/common/exception/service-exception.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { OAuth2ClientRepository } from '../../src/system/oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from '../../src/system/oauth2/oauth2-client.service.js';
import { OAuth2TokenRepository } from '../../src/system/oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { UserService } from '../../src/system/user/user.service.js';
import { clock, connect, createTenant, createUser, disconnect, exec, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };
let tokens: OAuth2TokenService;

beforeAll(async () => {
  resources = await connect();
  const { dataSource, redis } = resources;
  tokens = new OAuth2TokenService(
    dataSource,
    redis,
    new UserService(dataSource, clock, new UserRepository()),
    new OAuth2ClientService(dataSource, new OAuth2ClientRepository(), clock),
    new OAuth2TokenRepository(clock),
  );
});

afterAll(async () => {
  await disconnect(resources);
});

async function serviceError(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    throw error;
  }
  return 'ok';
}

async function fixture() {
  const tag = suffix();
  const tenantId = await createTenant(resources.dataSource, `it-token-${tag}`);
  const otherTenant = await createTenant(resources.dataSource, `it-other-${tag}`);
  const userId = await createUser(resources.dataSource, tenantId, `tok${tag}`, 'pass1234');
  return { tenantId, otherTenant, userId, scope: TenantScope.of(tenantId) };
}

describe('OAuth2TokenService', () => {
  it('签发 UUID 令牌并按 Java 格式写 Redis 缓存', async () => {
    const { tenantId, userId, scope } = await fixture();
    const created = await tokens.createAccessToken(scope, userId, 2, 'default', null);
    expect(created.accessToken).toMatch(/^[0-9a-f]{32}$/);
    expect(created.refreshToken).toMatch(/^[0-9a-f]{32}$/);
    const key = `oauth2_access_token:${created.accessToken}`;
    const cached = JSON.parse((await resources.redis.get(key)) ?? 'null') as Record<string, unknown>;
    expect(Object.keys(cached)).toEqual([
      'id',
      'accessToken',
      'refreshToken',
      'userId',
      'userType',
      'userInfo',
      'clientId',
      'scopes',
      'expiresTime',
      'tenantId',
      'createTime',
      'updateTime',
      'creator',
      'updater',
      'deleted',
    ]);
    expect(cached.userInfo).toEqual({ nickname: expect.stringMatching(/^昵称tok/) as unknown, deptId: '103' });
    const ttl = await resources.redis.ttl(key);
    expect(ttl).toBeGreaterThan(0);
    expect(ttl).toBeLessThanOrEqual(1800);

    const user = await tokens.checkAccessToken(created.accessToken);
    expect(user).toMatchObject({ id: userId, tenantId, userType: 2 });
    expect(user.info).toEqual({ nickname: expect.stringMatching(/^昵称tok/) as unknown, deptId: '103' });
    // 访问令牌查不到时按刷新令牌识别（Java getAccessToken 的兜底）
    expect((await tokens.checkAccessToken(created.refreshToken)).id).toBe(userId);
    expect(await serviceError(tokens.checkAccessToken('0'.repeat(32)))).toBe('401:访问令牌不存在');
  });

  it('刷新与登出只作用于令牌所属租户', async () => {
    const { otherTenant, userId, scope } = await fixture();
    const created = await tokens.createAccessToken(scope, userId, 2, 'default', null);
    expect(await serviceError(tokens.refreshAccessToken(TenantScope.of(otherTenant), created.refreshToken, 'default', null))).toBe(
      '400:无效的刷新令牌',
    );
    expect(await tokens.removeAccessToken(TenantScope.of(otherTenant), created.accessToken, null)).toBeNull();
    expect((await tokens.checkAccessToken(created.accessToken)).id).toBe(userId);

    const refreshed = await tokens.refreshAccessToken(scope, created.refreshToken, 'default', null);
    expect(refreshed.refreshToken).toBe(created.refreshToken);
    expect(refreshed.accessToken).not.toBe(created.accessToken);
    expect(await serviceError(tokens.refreshAccessToken(scope, created.refreshToken, 'other', null))).toBe(
      '1002020000:OAuth2 客户端不存在',
    );

    // 登出删除同一刷新令牌下的全部访问令牌与刷新令牌，并清掉缓存
    expect((await tokens.removeAccessToken(scope, created.accessToken, null))?.id).toBe(created.id);
    for (const token of [created.accessToken, refreshed.accessToken]) {
      expect(await serviceError(tokens.checkAccessToken(token))).toBe('401:访问令牌不存在');
      expect(await resources.redis.exists(`oauth2_access_token:${token}`)).toBe(0);
    }
    expect(await tokens.removeAccessToken(scope, created.accessToken, null)).toBeNull();
    expect(await serviceError(tokens.refreshAccessToken(scope, created.refreshToken, 'default', null))).toBe(
      '400:无效的刷新令牌',
    );
  });

  it('用户停用后不能签发与刷新；刷新令牌过期时删除该组令牌并返回 401', async () => {
    const { userId, scope } = await fixture();
    const created = await tokens.createAccessToken(scope, userId, 2, 'default', null);
    await exec(resources.dataSource, 'UPDATE system_users SET status = 1 WHERE id = ?', [userId.toString()]);
    expect(await serviceError(tokens.refreshAccessToken(scope, created.refreshToken, 'default', null))).toBe(
      '400:无效的刷新令牌',
    );
    expect(await serviceError(tokens.createAccessToken(scope, userId, 2, 'default', null))).toBe(
      '1002000001:登录失败，账号被禁用',
    );
    await exec(
      resources.dataSource,
      "UPDATE system_oauth2_refresh_token SET expires_time = '2000-01-01 00:00:00' WHERE refresh_token = ?",
      [created.refreshToken],
    );
    expect(await serviceError(tokens.refreshAccessToken(scope, created.refreshToken, 'default', null))).toBe(
      '401:刷新令牌已过期',
    );
    expect(await serviceError(tokens.checkAccessToken(created.accessToken))).toBe('401:访问令牌不存在');
  });

  it('并发登出同一令牌只有一个请求删除成功', async () => {
    const { userId, scope } = await fixture();
    const created = await tokens.createAccessToken(scope, userId, 2, 'default', null);
    const results = await Promise.all(
      Array.from({ length: 6 }, () => tokens.removeAccessToken(scope, created.accessToken, null)),
    );
    expect(results.filter((item) => item !== null)).toHaveLength(1);
  });
});
