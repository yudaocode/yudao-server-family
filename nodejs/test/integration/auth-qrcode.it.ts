/**
 * 扫码登录三段 Lua 在真 Redis 上的语义（同 Go TestQrcodeStoreLua）：创建不覆盖、TTL 180 秒、凭证错误、别的租户读不到、
 * 同一用户重复确认、其他用户不能覆盖、只能领取一次、领取后不能确认。只写、删 auth_qrcode:{随机编号}:* 键。
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { ServiceException } from '../../src/framework/common/exception/service-exception.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { AuthQrcodeService, qrcodeKey, QRCODE_CREATE_SCRIPT, sha256Hex } from '../../src/system/auth/auth-qrcode.service.js';
import { AuthQrcodeStatus } from '../../src/system/enums/auth-qrcode-status.js';
import { connect, disconnect } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

async function errorCode(promise: Promise<unknown>): Promise<number | null> {
  try {
    await promise;
    return null;
  } catch (error) {
    if (error instanceof ServiceException) {
      return error.code;
    }
    throw error;
  }
}

describe('扫码登录二维码（真 Redis）', () => {
  it('创建、等待、确认、领取一次与租户隔离', async () => {
    const service = new AuthQrcodeService(resources.redis);
    const scope = TenantScope.of(1n);
    const other = TenantScope.of(2n);
    const created = await service.createAuthQrcode(scope);
    const key = qrcodeKey(scope, created.qrcodeId);
    try {
      expect(created.qrcodeId).toMatch(/^[0-9a-f]{32}$/);
      expect(created.secret).toMatch(/^[0-9a-f]{32}$/);
      expect([created.qrContent, created.expiresIn]).toEqual([`YuDaoLogin:${created.qrcodeId}`, 180]);
      expect(await resources.redis.hGetAll(key)).toEqual({ status: '0', secretHash: sha256Hex(created.secret) });
      const ttl = await resources.redis.ttl(key);
      expect(ttl).toBeGreaterThan(170);
      expect(ttl).toBeLessThanOrEqual(180);
      // 同编号不覆盖
      const again = await resources.redis.eval(QRCODE_CREATE_SCRIPT, { keys: [key], arguments: ['0', sha256Hex('x'), '180'] });
      expect(Number(again)).toBe(0);

      expect(await service.pollAuthQrcode(scope, created.qrcodeId, created.secret)).toEqual({
        status: AuthQrcodeStatus.WAITING,
        userId: null,
      });
      expect(await errorCode(service.pollAuthQrcode(scope, created.qrcodeId, 'wrong'))).toBe(1_002_000_009);
      expect(await errorCode(service.pollAuthQrcode(other, created.qrcodeId, created.secret))).toBe(1_002_000_009);
      expect(await errorCode(service.confirmAuthQrcode(other, created.qrcodeId, 9n))).toBe(1_002_000_009);
      await service.confirmAuthQrcode(scope, created.qrcodeId, 9n);
      await service.confirmAuthQrcode(scope, created.qrcodeId, 9n);
      expect(await errorCode(service.confirmAuthQrcode(scope, created.qrcodeId, 10n))).toBe(1_002_000_010);
      // 确认不刷新 TTL
      expect(await resources.redis.ttl(key)).toBeLessThanOrEqual(ttl);

      expect(await service.pollAuthQrcode(scope, created.qrcodeId, created.secret)).toEqual({
        status: AuthQrcodeStatus.CONFIRMED,
        userId: 9n,
      });
      expect(await resources.redis.exists(key)).toBe(0);
      expect(await errorCode(service.pollAuthQrcode(scope, created.qrcodeId, created.secret))).toBe(1_002_000_009);
      expect(await errorCode(service.confirmAuthQrcode(scope, created.qrcodeId, 9n))).toBe(1_002_000_009);
    } finally {
      await resources.redis.del([key, qrcodeKey(other, created.qrcodeId)]);
    }
  });

  it('8 个并发领取只有一个拿到用户', async () => {
    const service = new AuthQrcodeService(resources.redis);
    const scope = TenantScope.of(1n);
    const created = await service.createAuthQrcode(scope);
    try {
      await service.confirmAuthQrcode(scope, created.qrcodeId, 9n);
      const results = await Promise.allSettled(
        Array.from({ length: 8 }, () => service.pollAuthQrcode(scope, created.qrcodeId, created.secret)),
      );
      expect(results.filter((result) => result.status === 'fulfilled')).toHaveLength(1);
    } finally {
      await resources.redis.del(qrcodeKey(scope, created.qrcodeId));
    }
  });
});
