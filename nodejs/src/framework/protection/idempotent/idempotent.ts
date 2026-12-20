/**
 * 幂等注解，对应 Java `@Idempotent`（属性与默认值相同）。
 *
 * 用法：`@Idempotent({ timeout: 10, message: '正在处理，请勿重复提交', keyResolver: UserIdempotentKeyResolver })`，
 * 与 `@Route` 放在同一个控制器方法上，由 {@link IdempotentInterceptor} 生效。
 */
import { SetMetadata } from '@nestjs/common';

import { toMillis, type TimeUnit } from '../time-unit.js';
import { DefaultIdempotentKeyResolver, type IdempotentKeyResolverClass } from './key-resolver.js';

export interface IdempotentOptions {
  /** 幂等的超时时间，默认 1；执行时间超过它，请求还是会进来。 */
  readonly timeout?: number;
  /** 时间单位，默认 SECONDS。 */
  readonly timeUnit?: TimeUnit;
  /** 重复请求的提示，默认「重复请求，请稍后重试」。 */
  readonly message?: string;
  /** 使用的 Key 解析器，默认 DefaultIdempotentKeyResolver（全局级别）。 */
  readonly keyResolver?: IdempotentKeyResolverClass;
  /** Key 参数，ExpressionIdempotentKeyResolver 用它作表达式。 */
  readonly keyArg?: string;
  /** 发生异常时删除 Key，默认 true（执行失败后允许立刻重试）。 */
  readonly deleteKeyWhenException?: boolean;
}

export interface ResolvedIdempotent {
  readonly timeout: number;
  readonly timeUnit: TimeUnit;
  readonly message: string;
  readonly keyResolver: IdempotentKeyResolverClass;
  readonly keyArg: string;
  readonly deleteKeyWhenException: boolean;
}

export const IDEMPOTENT_METADATA = 'yudao:idempotent';

export function Idempotent(options: IdempotentOptions = {}): MethodDecorator {
  const resolved: ResolvedIdempotent = {
    timeout: options.timeout ?? 1,
    timeUnit: options.timeUnit ?? 'SECONDS',
    message: options.message ?? '重复请求，请稍后重试',
    keyResolver: options.keyResolver ?? DefaultIdempotentKeyResolver,
    keyArg: options.keyArg ?? '',
    deleteKeyWhenException: options.deleteKeyWhenException ?? true,
  };
  // Redis 的 PX 必须是正整数；Java 里 0 或负数会被 Redis 拒绝并在请求时报系统异常，这里启动时直接报错
  if (toMillis(resolved.timeout, resolved.timeUnit) < 1) {
    throw new Error(`@Idempotent 的超时时间折算后不足 1 毫秒：${resolved.timeout} ${resolved.timeUnit}`);
  }
  return SetMetadata(IDEMPOTENT_METADATA, resolved);
}
