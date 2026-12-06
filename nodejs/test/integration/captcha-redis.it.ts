/**
 * 验证码在真 Redis 上的一次性语义：一级挑战 GETDEL、二级票据 DEL，并发时都只有一个请求成功；键名与 TTL 同 AJ。
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { CaptchaEngine } from '../../src/framework/captcha/captcha-engine.js';
import { encrypt, parsePoint } from '../../src/framework/captcha/codec.js';
import { RedisCaptchaStore } from '../../src/framework/redis/captcha-store.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { connect, disconnect } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };
let engine: CaptchaEngine;

beforeAll(async () => {
  resources = await connect();
  engine = (await CaptchaEngine.create({ type: 'blockPuzzle', waterMark: '芋道源码' }, new RedisCaptchaStore(resources.redis)))
    .engine;
});

afterAll(async () => {
  await disconnect(resources);
});

describe('滑块验证码（真 Redis）', () => {
  it('一级键 TTL 120 秒；8 个并发校验只发一张票据，票据 TTL 180 秒且只能消费一次', async () => {
    const generated = await engine.get();
    if ('code' in generated) {
      throw new Error(generated.msg);
    }
    const key = `RUNNING:CAPTCHA:${generated.token}`;
    const ttl = await resources.redis.ttl(key);
    expect(ttl).toBeGreaterThan(100);
    expect(ttl).toBeLessThanOrEqual(120);
    const answer = parsePoint((await resources.redis.get(key)) ?? '');
    const plain = JSON.stringify({ x: answer?.x, y: 5 });
    const pointJson = encrypt(plain, generated.secretKey);

    const results = await Promise.all(Array.from({ length: 8 }, () => engine.check(generated.token, pointJson)));
    expect(results.filter((item) => item === null)).toHaveLength(1);
    expect(results.filter((item) => item?.code === '6110')).toHaveLength(7);

    const ticket = encrypt(`${generated.token}---${plain}`, generated.secretKey);
    const secondKey = `RUNNING:CAPTCHA:second-${ticket}`;
    expect(await resources.redis.get(secondKey)).toBe(generated.token);
    const secondTtl = await resources.redis.ttl(secondKey);
    expect(secondTtl).toBeGreaterThan(160);
    expect(secondTtl).toBeLessThanOrEqual(180);

    const verifications = await Promise.all(Array.from({ length: 8 }, () => engine.verification(ticket)));
    expect(verifications.filter((item) => item.passed)).toHaveLength(1);
  });
});
