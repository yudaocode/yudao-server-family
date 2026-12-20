import { createHash } from 'node:crypto';

import { Reflector } from '@nestjs/core';
import { describe, expect, it } from 'vitest';

import { ServiceException } from '../../common/exception/service-exception.js';
import { MemoryRateLimiterStore } from '../memory-stores.js';
import { fakeContext, run } from '../test-support.js';
import {
  ClientIpRateLimiterKeyResolver,
  DefaultRateLimiterKeyResolver,
  ExpressionRateLimiterKeyResolver,
  ServerNodeRateLimiterKeyResolver,
  UserRateLimiterKeyResolver,
  builtinRateLimiterKeyResolvers,
} from './key-resolver.js';
import { RateLimiter } from './rate-limiter.js';
import { RateLimiterInterceptor } from './rate-limiter.interceptor.js';
import { type RateLimiterStore } from './rate-limiter-store.js';

const md5 = (text: string): string => createHash('md5').update(text, 'utf8').digest('hex');

class Demo {
  @RateLimiter({ count: 2, time: 10 })
  byDefault(): void {}

  @RateLimiter({ count: 1, message: '操作太快了', keyResolver: UserRateLimiterKeyResolver })
  byUser(): void {}

  @RateLimiter({ count: 1, message: '   ', keyResolver: ClientIpRateLimiterKeyResolver })
  byIp(): void {}

  @RateLimiter({ count: 1, keyResolver: ServerNodeRateLimiterKeyResolver })
  byNode(): void {}

  @RateLimiter({ count: 1, keyResolver: ExpressionRateLimiterKeyResolver, keyArg: "'sms:' + #body.mobile" })
  byExpression(): void {}

  @RateLimiter({ count: 3, time: 1, timeUnit: 'MINUTES' })
  perMinute(): void {}

  plain(): void {}
}

function setup(now: { value: number }) {
  const store = new MemoryRateLimiterStore(() => now.value);
  const interceptor = new RateLimiterInterceptor(new Reflector(), store);
  return { store, interceptor };
}

async function failure(promise: Promise<unknown>): Promise<ServiceException> {
  try {
    await promise;
  } catch (error) {
    return error as ServiceException;
  }
  throw new Error('预期抛出异常');
}

describe('RateLimiterInterceptor', () => {
  it('没有 @RateLimiter 的方法直接放行', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await expect(run(interceptor, fakeContext(Demo, 'plain'))).resolves.toBe('ok');
    expect(store.limiters.size).toBe(0);
  });

  it('默认解析器：Key 为 rate_limiter:md5(签名 + 参数)，超限 429 + 默认文案', async () => {
    const now = { value: 1_000 };
    const { store, interceptor } = setup(now);
    const context = () => fakeContext(Demo, 'byDefault', { params: { id: '5' }, query: { a: '1' }, body: '{"x":1}', contentType: 'application/json' });
    await run(interceptor, context());
    await run(interceptor, context());
    const error = await failure(run(interceptor, context()));
    expect(error).toBeInstanceOf(ServiceException);
    expect(error.code).toBe(429);
    expect(error.message).toBe('请求过于频繁，请稍后重试');
    const expectedKey = `rate_limiter:${md5('Demo.byDefault' + '5,{"a":"1"},{"x":1}')}`;
    expect([...store.limiters.keys()]).toEqual([expectedKey]);
  });

  it('注解 message 覆盖默认文案，空白 message 仍用默认文案', async () => {
    const { interceptor } = setup({ value: 0 });
    const user = { id: 3n, userType: 2 };
    await run(interceptor, fakeContext(Demo, 'byUser', { user }));
    const custom = await failure(run(interceptor, fakeContext(Demo, 'byUser', { user })));
    expect(custom.code).toBe(429);
    expect(custom.message).toBe('操作太快了');

    await run(interceptor, fakeContext(Demo, 'byIp'));
    const blank = await failure(run(interceptor, fakeContext(Demo, 'byIp')));
    expect(blank.message).toBe('请求过于频繁，请稍后重试');
  });

  it('用户解析器：md5(签名 + 参数 + 用户编号 + 用户类型)，不同用户互不影响，未登录为 null', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await run(interceptor, fakeContext(Demo, 'byUser', { user: { id: 3n, userType: 2 } }));
    await run(interceptor, fakeContext(Demo, 'byUser', { user: { id: 4n, userType: 2 } }));
    await run(interceptor, fakeContext(Demo, 'byUser'));
    expect([...store.limiters.keys()].sort()).toEqual(
      [md5('Demo.byUser' + '32'), md5('Demo.byUser' + '42'), md5('Demo.byUser' + 'nullnull')].map((k) => `rate_limiter:${k}`).sort(),
    );
  });

  it('客户端 IP 解析器：md5(签名 + 参数 + IP)，按 IP 分别计数', async () => {
    const { store, interceptor } = setup({ value: 0 });
    await run(interceptor, fakeContext(Demo, 'byIp', { ip: '1.1.1.1' }));
    await run(interceptor, fakeContext(Demo, 'byIp', { ip: '2.2.2.2' }));
    expect([...store.limiters.keys()].sort()).toEqual(
      [md5('Demo.byIp1.1.1.1'), md5('Demo.byIp2.2.2.2')].map((k) => `rate_limiter:${k}`).sort(),
    );
    await expect(run(interceptor, fakeContext(Demo, 'byIp', { ip: '3.3.3.3' }))).resolves.toBe('ok');
  });

  it('服务节点解析器：md5(签名 + 参数 + 地址@进程号)', () => {
    const resolver = new ServerNodeRateLimiterKeyResolver(() => '10.1.1.1@42');
    const key = resolver.resolve({
      signature: 'Demo.byNode',
      args: ['a', null, 1],
      variables: {},
      loginUserId: null,
      loginUserType: null,
      clientIp: '',
    });
    expect(key).toBe(md5('Demo.byNode' + 'a,,1' + '10.1.1.1@42'));
  });

  it('表达式解析器：keyArg 的结果直接作 Key，不做 md5', async () => {
    const { store, interceptor } = setup({ value: 0 });
    const context = () => fakeContext(Demo, 'byExpression', { body: '{"mobile":"138"}', contentType: 'application/json' });
    await run(interceptor, context());
    expect([...store.limiters.keys()]).toEqual(['rate_limiter:sms:138']);
    expect((await failure(run(interceptor, context()))).code).toBe(429);
  });

  it('窗口过后可再次请求（过期后重置）', async () => {
    const now = { value: 0 };
    const { interceptor } = setup(now);
    const context = () => fakeContext(Demo, 'perMinute');
    for (let i = 0; i < 3; i++) {
      await run(interceptor, context());
    }
    expect((await failure(run(interceptor, context()))).code).toBe(429);
    now.value = 59_999;
    expect((await failure(run(interceptor, context()))).code).toBe(429);
    now.value = 60_001;
    await expect(run(interceptor, context())).resolves.toBe('ok');
  });

  it('超限时不执行处理方法，放行时返回处理方法的结果', async () => {
    const { interceptor } = setup({ value: 0 });
    let called = 0;
    const handle = () => ++called;
    await expect(run(interceptor, fakeContext(Demo, 'byUser'), handle)).resolves.toBe(1);
    await failure(run(interceptor, fakeContext(Demo, 'byUser'), handle));
    expect(called).toBe(1);
  });

  it('自定义解析器未注册时报错', async () => {
    class Custom {
      resolve(): string {
        return 'x';
      }
    }
    class Other {
      @RateLimiter({ keyResolver: Custom })
      method(): void {}
    }
    const interceptor = new RateLimiterInterceptor(new Reflector(), new MemoryRateLimiterStore(() => 0), builtinRateLimiterKeyResolvers());
    await expect(run(interceptor, fakeContext(Other, 'method'))).rejects.toThrow('找不到对应的 RateLimiterKeyResolver');
    const registered = new RateLimiterInterceptor(new Reflector(), new MemoryRateLimiterStore(() => 0), [new Custom()]);
    await expect(run(registered, fakeContext(Other, 'method'))).resolves.toBe('ok');
  });

  it('存储异常原样抛出（不当作限流）', async () => {
    const store: RateLimiterStore = { tryAcquire: () => Promise.reject(new Error('redis down')) };
    const interceptor = new RateLimiterInterceptor(new Reflector(), store);
    await expect(run(interceptor, fakeContext(Demo, 'byDefault'))).rejects.toThrow('redis down');
  });

  it('默认解析器实例按类登记', () => {
    expect(builtinRateLimiterKeyResolvers().map((r) => r.constructor)).toContain(DefaultRateLimiterKeyResolver);
  });
});

describe('@RateLimiter 参数校验', () => {
  it('次数非正或时间折算后不足 1 秒时在装饰阶段报错', () => {
    expect(() => RateLimiter({ count: 0 })).toThrow('count');
    expect(() => RateLimiter({ time: 500, timeUnit: 'MILLISECONDS' })).toThrow('不足 1 秒');
  });
});
