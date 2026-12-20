/**
 * 拦截声明了 `@Idempotent` 的处理方法，实现幂等，对应 Java IdempotentAspect（@Around）：
 * 先 SET NX 锁定 Key，失败抛 900；放行后处理方法抛异常时按 deleteKeyWhenException 删除 Key 再原样抛出。
 * 成功返回时不删除 Key，靠超时自然过期（Java 注释：那是分布式锁的场景，用 lock4j）。
 */
import { type CallHandler, type ExecutionContext, Inject, Injectable, type NestInterceptor, Optional } from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import type { Observable } from 'rxjs';
import { catchError, from, mergeMap } from 'rxjs';

import { exception0 } from '../../common/exception/service-exception.js';
import { getLogger } from '../../config/logger.js';
import { buildKeyContext, joinMethodArgs } from '../key-context.js';
import { REPEATED_REQUESTS } from '../protection-errors.js';
import { IDEMPOTENT_METADATA, type ResolvedIdempotent } from './idempotent.js';
import { IDEMPOTENT_STORE, type IdempotentStore } from './idempotent-store.js';
import { builtinIdempotentKeyResolvers, type IdempotentKeyResolver } from './key-resolver.js';

const logger = getLogger('idempotent');

/** 注入自定义解析器（按类匹配）；不提供时只有三个内置解析器。 */
export const IDEMPOTENT_KEY_RESOLVERS = Symbol('IDEMPOTENT_KEY_RESOLVERS');

@Injectable()
export class IdempotentInterceptor implements NestInterceptor {
  private readonly keyResolvers = new Map<unknown, IdempotentKeyResolver>();

  constructor(
    @Inject(Reflector) private readonly reflector: Reflector,
    @Inject(IDEMPOTENT_STORE) private readonly store: IdempotentStore,
    @Optional() @Inject(IDEMPOTENT_KEY_RESOLVERS) resolvers?: readonly IdempotentKeyResolver[],
  ) {
    for (const resolver of resolvers ?? builtinIdempotentKeyResolvers()) {
      this.keyResolvers.set(resolver.constructor, resolver);
    }
  }

  intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> {
    const options = this.reflector.get<ResolvedIdempotent | undefined>(IDEMPOTENT_METADATA, context.getHandler());
    if (options === undefined) {
      return next.handle();
    }
    return from(this.lock(context, options)).pipe(
      mergeMap((key) =>
        next.handle().pipe(
          catchError(async (error: unknown) => {
            // 参考美团 GTIS：业务失败时删除 Key，避免下次请求无法正常执行（Java 里删除失败的异常会盖掉原异常，这里同样）
            if (options.deleteKeyWhenException) {
              await this.store.delete(key);
            }
            throw error;
          }),
        ),
      ),
    );
  }

  private async lock(context: ExecutionContext, options: ResolvedIdempotent): Promise<string> {
    const keyResolver = this.keyResolvers.get(options.keyResolver);
    if (keyResolver === undefined) {
      throw new Error('找不到对应的 IdempotentKeyResolver');
    }
    const keyContext = buildKeyContext(context);
    const key = keyResolver.resolve(keyContext, options);
    const success = await this.store.setIfAbsent(key, options.timeout, options.timeUnit);
    if (!success) {
      logger.info({ signature: keyContext.signature, args: joinMethodArgs(keyContext.args) }, '存在重复请求');
      throw exception0(REPEATED_REQUESTS.code, options.message);
    }
    return key;
  }
}
