/**
 * 社交授权 state 在真 Redis 上的一次性语义：值与绑定一致才删除，上下文不符不消耗；并发消费只有一个成功；TTL 24 小时。
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import type { RedisClient } from '../../src/framework/redis/redis.js';
import { RedisStateStore, STATE_KEY_PREFIX } from '../../src/system/social/provider/state.js';
import { connect, disconnect } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

describe('社交授权 state（真 Redis）', () => {
  it('比较并删除；上下文不符不消耗；TTL 24 小时', async () => {
    const store = new RedisStateStore(resources.redis);
    const state = `it-${Date.now()}-a`;
    await store.save(state, '1:2:20:7');
    const ttl = await resources.redis.ttl(STATE_KEY_PREFIX + state);
    expect(ttl).toBeGreaterThan(86_300);
    expect(ttl).toBeLessThanOrEqual(86_400);
    expect(await store.consume(state, '9:2:20:7')).toBe(false);
    expect(await resources.redis.get(STATE_KEY_PREFIX + state)).toBe('1:2:20:7');
    expect(await store.consume(state, '1:2:20:7')).toBe(true);
    expect(await resources.redis.exists(STATE_KEY_PREFIX + state)).toBe(0);
    expect(await store.consume(state, '1:2:20:7')).toBe(false);
    expect(await store.consume(`it-${Date.now()}-missing`, '1:2:20:7')).toBe(false);
  });

  it('16 个并发消费只有一个成功', async () => {
    const store = new RedisStateStore(resources.redis);
    const state = `it-${Date.now()}-b`;
    await store.save(state, 'binding');
    const results = await Promise.all(Array.from({ length: 16 }, () => store.consume(state, 'binding')));
    expect(results.filter(Boolean)).toHaveLength(1);
  });
});
