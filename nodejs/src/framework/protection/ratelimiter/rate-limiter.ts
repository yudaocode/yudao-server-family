/**
 * 限流注解，对应 Java `@RateLimiter`（属性与默认值相同）。
 *
 * 用法：`@RateLimiter({ count: 10, time: 1, timeUnit: 'MINUTES', keyResolver: ClientIpRateLimiterKeyResolver })`，
 * 与 `@Route` 放在同一个控制器方法上，由 {@link RateLimiterInterceptor} 生效。
 */
import { SetMetadata } from '@nestjs/common';

import { toSeconds, type TimeUnit } from '../time-unit.js';
import { DefaultRateLimiterKeyResolver, type RateLimiterKeyResolverClass } from './key-resolver.js';

export interface RateLimiterOptions {
  /** 限流的时间，默认 1。 */
  readonly time?: number;
  /** 时间单位，默认 SECONDS。 */
  readonly timeUnit?: TimeUnit;
  /** 限流次数，默认 100。 */
  readonly count?: number;
  /** 超限的提示；为空白时用 TOO_MANY_REQUESTS 的默认文案。 */
  readonly message?: string;
  /** 使用的 Key 解析器，默认 DefaultRateLimiterKeyResolver（全局级别）。 */
  readonly keyResolver?: RateLimiterKeyResolverClass;
  /** Key 参数，ExpressionRateLimiterKeyResolver 用它作表达式。 */
  readonly keyArg?: string;
}

/** 补齐默认值后的注解属性。 */
export interface ResolvedRateLimiter {
  readonly time: number;
  readonly timeUnit: TimeUnit;
  readonly count: number;
  readonly message: string;
  readonly keyResolver: RateLimiterKeyResolverClass;
  readonly keyArg: string;
}

export const RATE_LIMITER_METADATA = 'yudao:rate-limiter';

export function RateLimiter(options: RateLimiterOptions = {}): MethodDecorator {
  const resolved: ResolvedRateLimiter = {
    time: options.time ?? 1,
    timeUnit: options.timeUnit ?? 'SECONDS',
    count: options.count ?? 100,
    message: options.message ?? '',
    keyResolver: options.keyResolver ?? DefaultRateLimiterKeyResolver,
    keyArg: options.keyArg ?? '',
  };
  if (!Number.isInteger(resolved.count) || resolved.count <= 0) {
    throw new Error(`@RateLimiter 的 count 必须是正整数：${resolved.count}`);
  }
  // Java RateLimiterRedisDAO 把时间按 timeUnit.toSeconds 取整，不足 1 秒会得到 0 的窗口（Redisson 里等于不限流）；这里启动时直接报错
  if (toSeconds(resolved.time, resolved.timeUnit) < 1) {
    throw new Error(`@RateLimiter 的时间折算后不足 1 秒：${resolved.time} ${resolved.timeUnit}`);
  }
  return SetMetadata(RATE_LIMITER_METADATA, resolved);
}
