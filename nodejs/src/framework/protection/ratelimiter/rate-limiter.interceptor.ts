/**
 * 拦截声明了 `@RateLimiter` 的处理方法，实现限流，对应 Java RateLimiterAspect（@Before）。
 *
 * 超限时抛 ServiceException(429, 注解 message 或默认文案)，由全局过滤器转成 HTTP 200 + {code, data, msg}。
 */
import { type CallHandler, type ExecutionContext, Inject, Injectable, type NestInterceptor, Optional } from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import type { Observable } from 'rxjs';
import { from, mergeMap } from 'rxjs';

import { exception0 } from '../../common/exception/service-exception.js';
import { getLogger } from '../../config/logger.js';
import { isBlank } from '../../common/util/string/string.js';
import { buildKeyContext, joinMethodArgs } from '../key-context.js';
import { TOO_MANY_REQUESTS } from '../protection-errors.js';
import { builtinRateLimiterKeyResolvers, type RateLimiterKeyResolver } from './key-resolver.js';
import { RATE_LIMITER_METADATA, type ResolvedRateLimiter } from './rate-limiter.js';
import { RATE_LIMITER_STORE, type RateLimiterStore } from './rate-limiter-store.js';

const logger = getLogger('rate-limiter');

/** 注入自定义解析器（按类匹配，同 Java 的 Map<Class, Resolver>）；不提供时只有五个内置解析器。 */
export const RATE_LIMITER_KEY_RESOLVERS = Symbol('RATE_LIMITER_KEY_RESOLVERS');

@Injectable()
export class RateLimiterInterceptor implements NestInterceptor {
  private readonly keyResolvers = new Map<unknown, RateLimiterKeyResolver>();

  constructor(
    @Inject(Reflector) private readonly reflector: Reflector,
    @Inject(RATE_LIMITER_STORE) private readonly store: RateLimiterStore,
    @Optional() @Inject(RATE_LIMITER_KEY_RESOLVERS) resolvers?: readonly RateLimiterKeyResolver[],
  ) {
    for (const resolver of resolvers ?? builtinRateLimiterKeyResolvers()) {
      this.keyResolvers.set(resolver.constructor, resolver);
    }
  }

  intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> {
    const options = this.reflector.get<ResolvedRateLimiter | undefined>(RATE_LIMITER_METADATA, context.getHandler());
    if (options === undefined) {
      return next.handle();
    }
    return from(this.acquire(context, options)).pipe(mergeMap(() => next.handle()));
  }

  private async acquire(context: ExecutionContext, options: ResolvedRateLimiter): Promise<void> {
    const keyResolver = this.keyResolvers.get(options.keyResolver);
    if (keyResolver === undefined) {
      throw new Error('找不到对应的 RateLimiterKeyResolver');
    }
    const keyContext = buildKeyContext(context);
    const key = keyResolver.resolve(keyContext, options);
    const success = await this.store.tryAcquire(key, options.count, options.time, options.timeUnit);
    if (!success) {
      logger.info({ signature: keyContext.signature, args: joinMethodArgs(keyContext.args) }, '请求过于频繁');
      // StrUtil.blankToDefault：message 为空白时用默认文案
      throw exception0(TOO_MANY_REQUESTS.code, isBlank(options.message) ? TOO_MANY_REQUESTS.msg : options.message);
    }
  }
}
