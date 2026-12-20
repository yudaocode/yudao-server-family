import { createHash } from 'node:crypto';

import { Reflector } from '@nestjs/core';
import { describe, expect, it } from 'vitest';

import { ServiceException } from '../../common/exception/service-exception.js';
import type { RedisClient } from '../../redis/redis.js';
import { MemoryIdempotentStore } from '../memory-stores.js';
import { fakeContext, run } from '../test-support.js';
import { Idempotent } from './idempotent.js';
import { IdempotentInterceptor } from './idempotent.interceptor.js';
import { RedisIdempotentStore, type KeyValueRedis } from './idempotent-store.js';
import {
  DefaultIdempotentKeyResolver,
  ExpressionIdempotentKeyResolver,
  UserIdempotentKeyResolver,
  builtinIdempotentKeyResolvers,
} from './key-resolver.js';

const md5 = (text: string): string => createHash('md5').update(text, 'utf8').digest('hex');

// 类型检查：项目的 Redis 客户端满足 RedisIdempotentStore 需要的能力
export const _redisClientFits = (client: RedisClient): KeyValueRedis => client;

class Demo {
  @Idempotent()
  byDefault(): void {}

  @Idempotent({ timeout: 5, message: '正在提交，请勿重复操作', keyResolver: UserIdempotentKeyResolver })
  byUser(): void {}

  @Idempotent({ keyResolver: ExpressionIdempotentKeyResolver, keyArg: "'order:' + #id" })
  byExpression(): void {}

  @Idempotent({ timeout: 2, deleteKeyWhenException: false })
  keepOnError(): void {}

  plain(): void {}
}

function setup(now: { value: number }) {
  const store = new MemoryIdempotentStore(() => now.value);
  return { store, interceptor: new IdempotentInterceptor(new Reflector(), store) };
}

async function failure(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise;
  } catch (error) {
    return error;
  }
  throw new Error('预期抛出异常');
}

describe('IdempotentInterceptor', () => {
  it('没有 @Idempotent 的方法直接放行', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await expect(run(interceptor, fakeContext(Demo, 'plain'))).resolves.toBe('ok');
    expect(store.entries.size).toBe(0);
  });

  it('默认解析器：Key 为 idempotent:md5(签名 + 参数)，重复请求 900 + 默认文案', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const context = () => fakeContext(Demo, 'byDefault', { params: { id: '9' } });
    await expect(run(interceptor, context())).resolves.toBe('ok');
    const error = (await failure(run(interceptor, context()))) as ServiceException;
    expect(error).toBeInstanceOf(ServiceException);
    expect(error.code).toBe(900);
    expect(error.message).toBe('重复请求，请稍后重试');
    expect([...store.entries.keys()]).toEqual([`idempotent:${md5('Demo.byDefault9')}`]);
  });

  it('用户解析器：注解 message 覆盖默认文案，不同用户互不影响', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const user3 = () => fakeContext(Demo, 'byUser', { user: { id: 3n, userType: 2 } });
    await run(interceptor, user3());
    const error = (await failure(run(interceptor, user3()))) as ServiceException;
    expect(error.code).toBe(900);
    expect(error.message).toBe('正在提交，请勿重复操作');
    await expect(run(interceptor, fakeContext(Demo, 'byUser', { user: { id: 4n, userType: 2 } }))).resolves.toBe('ok');
    expect([...store.entries.keys()].sort()).toEqual([md5('Demo.byUser32'), md5('Demo.byUser42')].map((k) => `idempotent:${k}`).sort());
  });

  it('表达式解析器：结果直接作 Key', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await run(interceptor, fakeContext(Demo, 'byExpression', { params: { id: '77' } }));
    expect([...store.entries.keys()]).toEqual(['idempotent:order:77']);
  });

  it('超时后可再次请求，超时前仍是重复请求', async () => {
    const now = { value: 0 };
    const { interceptor } = setup(now);
    const context = () => fakeContext(Demo, 'byDefault');
    await run(interceptor, context());
    now.value = 999;
    expect(((await failure(run(interceptor, context()))) as ServiceException).code).toBe(900);
    now.value = 1000;
    await expect(run(interceptor, context())).resolves.toBe('ok');
  });

  it('处理方法抛异常时删除 Key（默认），原异常原样抛出，可立即重试', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const boom = new Error('boom');
    const context = () => fakeContext(Demo, 'byDefault');
    expect(await failure(run(interceptor, context(), () => Promise.reject(boom)))).toBe(boom);
    expect(store.entries.size).toBe(0);
    await expect(run(interceptor, context())).resolves.toBe('ok');
  });

  it('deleteKeyWhenException=false 时异常后保留 Key，期间仍是重复请求', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const context = () => fakeContext(Demo, 'keepOnError');
    await failure(run(interceptor, context(), () => Promise.reject(new Error('boom'))));
    expect(store.entries.size).toBe(1);
    expect(((await failure(run(interceptor, context()))) as ServiceException).code).toBe(900);
  });

  it('处理方法成功返回时不删除 Key', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await run(interceptor, fakeContext(Demo, 'byDefault'));
    expect(store.entries.size).toBe(1);
  });

  it('业务异常（ServiceException）同样删除 Key 并原样抛出', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const business = new ServiceException(1_002_000_000, '业务失败');
    const thrown = await failure(run(interceptor, fakeContext(Demo, 'byDefault'), () => Promise.reject(business)));
    expect(thrown).toBe(business);
    expect(store.entries.size).toBe(0);
  });

  it('重复请求被拒绝时不执行处理方法，也不删除先到请求的 Key', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await run(interceptor, fakeContext(Demo, 'byDefault'));
    let called = 0;
    await failure(run(interceptor, fakeContext(Demo, 'byDefault'), () => ++called));
    expect(called).toBe(0);
    expect(store.entries.size).toBe(1);
  });

  it('默认解析器实例按类登记', () => {
    expect(builtinIdempotentKeyResolvers().map((r) => r.constructor)).toContain(DefaultIdempotentKeyResolver);
  });
});

describe('RedisIdempotentStore（假 Redis）', () => {
  it('SET idempotent:{key} 空串 NX PX；回复 OK 为加锁成功，null 为已存在；delete 为 DEL', async () => {
    const calls: unknown[][] = [];
    let reply: string | null = 'OK';
    const redis: KeyValueRedis = {
      set(key, value, options) {
        calls.push(['set', key, value, options]);
        return Promise.resolve(reply);
      },
      del(key) {
        calls.push(['del', key]);
        return Promise.resolve(1);
      },
    };
    const store = new RedisIdempotentStore(redis);
    await expect(store.setIfAbsent('k', 3, 'SECONDS')).resolves.toBe(true);
    reply = null;
    await expect(store.setIfAbsent('k', 2, 'MINUTES')).resolves.toBe(false);
    await store.delete('k');
    expect(calls).toEqual([
      ['set', 'idempotent:k', '', { condition: 'NX', expiration: { type: 'PX', value: 3000 } }],
      ['set', 'idempotent:k', '', { condition: 'NX', expiration: { type: 'PX', value: 120_000 } }],
      ['del', 'idempotent:k'],
    ]);
  });
});

describe('@Idempotent 参数校验', () => {
  it('超时折算后不足 1 毫秒时在装饰阶段报错', () => {
    expect(() => Idempotent({ timeout: 0 })).toThrow('不足 1 毫秒');
    expect(() => Idempotent({ timeout: 500, timeUnit: 'NANOSECONDS' })).toThrow('不足 1 毫秒');
  });
});
