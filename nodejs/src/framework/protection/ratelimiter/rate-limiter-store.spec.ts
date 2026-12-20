import { createClient } from 'redis';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import type { RedisClient } from '../../redis/redis.js';
import { RATE_LIMITER_SCRIPT, RedisRateLimiterStore, type ScriptRedis } from './rate-limiter-store.js';

// 类型检查：项目的 Redis 客户端满足 RedisRateLimiterStore 需要的能力
export const _redisClientFits = (client: RedisClient): ScriptRedis => client;

describe('RedisRateLimiterStore（假 Redis，核对传给 Lua 的 Key 与参数）', () => {
  it('Key 为 rate_limiter:{key} 与 {rate_limiter:{key}}:permits，窗口按 toSeconds 折算为毫秒', async () => {
    const calls: Array<{ script: string; keys: string[]; args: string[] }> = [];
    const redis: ScriptRedis = {
      eval(script, options) {
        calls.push({ script, keys: options.keys, args: options.arguments });
        return Promise.resolve(calls.length === 1 ? 1 : 0);
      },
    };
    const store = new RedisRateLimiterStore(redis, () => 123_456, () => 'member-1');
    await expect(store.tryAcquire('abc', 10, 2, 'MINUTES')).resolves.toBe(true);
    await expect(store.tryAcquire('abc', 10, 2, 'MINUTES')).resolves.toBe(false);
    expect(calls[0]).toEqual({
      script: RATE_LIMITER_SCRIPT,
      keys: ['rate_limiter:abc', '{rate_limiter:abc}:permits'],
      args: ['10', '120000', '123456', 'member-1'],
    });
  });
});

// 真 Redis 上验证 Lua 语义：只在提供 YUDAO_TEST_REDIS_URL 时运行（默认单测不连 Redis）。
const redisUrl = process.env.YUDAO_TEST_REDIS_URL;

describe.skipIf(redisUrl === undefined)('RedisRateLimiterStore（真 Redis）', () => {
  const client = createClient({ url: redisUrl });
  const prefix = `protect-test-${process.pid}-${Date.now()}`;
  const clock = { value: 1_000_000 };
  const store = new RedisRateLimiterStore(client as unknown as ScriptRedis, () => clock.value);

  beforeAll(async () => {
    await client.connect();
  });

  afterAll(async () => {
    const keys = await client.keys(`*${prefix}*`);
    if (keys.length > 0) {
      await client.del(keys);
    }
    await client.quit();
  });

  it('窗口内放行 count 次后拒绝，窗口外的记录释放后再放行', async () => {
    const key = `${prefix}-a`;
    clock.value = 1_000_000;
    expect(await store.tryAcquire(key, 2, 10, 'SECONDS')).toBe(true);
    clock.value = 1_003_000;
    expect(await store.tryAcquire(key, 2, 10, 'SECONDS')).toBe(true);
    clock.value = 1_005_000;
    expect(await store.tryAcquire(key, 2, 10, 'SECONDS')).toBe(false);
    // 第一次放行已滑出窗口（<= now - 10s），释放 1 个
    clock.value = 1_010_001;
    expect(await store.tryAcquire(key, 2, 10, 'SECONDS')).toBe(true);
    expect(await store.tryAcquire(key, 2, 10, 'SECONDS')).toBe(false);
  });

  it('配置哈希为 rate、interval(毫秒)、type=0，过期时间等于窗口长度且放行记录同步过期', async () => {
    const key = `${prefix}-b`;
    expect(await store.tryAcquire(key, 5, 30, 'SECONDS')).toBe(true);
    const name = `rate_limiter:${key}`;
    expect(await client.hGetAll(name)).toEqual({ rate: '5', interval: '30000', type: '0' });
    const ttl = await client.pTTL(name);
    expect(ttl).toBeGreaterThan(0);
    expect(ttl).toBeLessThanOrEqual(30_000);
    const permitsTtl = await client.pTTL(`{${name}}:permits`);
    expect(permitsTtl).toBeGreaterThan(0);
    expect(permitsTtl).toBeLessThanOrEqual(30_000);
  });

  it('配置变化时清空已放行记录并按新配置计数', async () => {
    const key = `${prefix}-c`;
    expect(await store.tryAcquire(key, 1, 10, 'SECONDS')).toBe(true);
    expect(await store.tryAcquire(key, 1, 10, 'SECONDS')).toBe(false);
    expect(await store.tryAcquire(key, 3, 10, 'SECONDS')).toBe(true);
    expect(await client.hGet(`rate_limiter:${key}`, 'rate')).toBe('3');
  });

  it('Key 过期后重新开始', async () => {
    const key = `${prefix}-d`;
    expect(await store.tryAcquire(key, 1, 1, 'SECONDS')).toBe(true);
    expect(await store.tryAcquire(key, 1, 1, 'SECONDS')).toBe(false);
    await new Promise((resolve) => setTimeout(resolve, 1200));
    clock.value += 1200;
    expect(await store.tryAcquire(key, 1, 1, 'SECONDS')).toBe(true);
  });
});
