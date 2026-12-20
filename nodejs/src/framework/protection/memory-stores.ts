/**
 * 内存版限流、幂等存储，只给单测用：带可注入时钟，语义与 Redis 实现一致
 * （限流的过期、窗口规则同 rate-limiter-store.ts 的 Lua；幂等同 SET NX PX、DEL）。
 */
import { toMillis, toSeconds, type TimeUnit } from './time-unit.js';
import type { IdempotentStore } from './idempotent/idempotent-store.js';
import type { RateLimiterStore } from './ratelimiter/rate-limiter-store.js';

export class MemoryIdempotentStore implements IdempotentStore {
  /** 完整 Redis Key（含 idempotent: 前缀）到过期时刻。 */
  readonly entries = new Map<string, number>();

  constructor(private readonly now: () => number) {}

  setIfAbsent(key: string, timeout: number, timeUnit: TimeUnit): Promise<boolean> {
    const redisKey = `idempotent:${key}`;
    const expireAt = this.entries.get(redisKey);
    if (expireAt !== undefined && expireAt > this.now()) {
      return Promise.resolve(false);
    }
    this.entries.set(redisKey, this.now() + toMillis(timeout, timeUnit));
    return Promise.resolve(true);
  }

  delete(key: string): Promise<void> {
    this.entries.delete(`idempotent:${key}`);
    return Promise.resolve();
  }
}

interface LimiterState {
  rate: number;
  intervalMs: number;
  expireAt: number;
  permits: number[];
}

export class MemoryRateLimiterStore implements RateLimiterStore {
  /** 完整 Redis Key（含 rate_limiter: 前缀）到状态。 */
  readonly limiters = new Map<string, LimiterState>();

  constructor(private readonly now: () => number) {}

  tryAcquire(key: string, count: number, time: number, timeUnit: TimeUnit): Promise<boolean> {
    const name = `rate_limiter:${key}`;
    const intervalMs = toSeconds(time, timeUnit) * 1000;
    const now = this.now();
    let state = this.limiters.get(name);
    if (state !== undefined && state.expireAt <= now) {
      this.limiters.delete(name);
      state = undefined;
    }
    if (state === undefined) {
      state = { rate: count, intervalMs, expireAt: now + intervalMs, permits: [] };
      this.limiters.set(name, state);
    } else if (state.rate !== count || state.intervalMs !== intervalMs) {
      state.rate = count;
      state.intervalMs = intervalMs;
      state.expireAt = now + intervalMs;
      state.permits = [];
    }
    state.permits = state.permits.filter((at) => at > now - intervalMs);
    if (state.permits.length >= count) {
      return Promise.resolve(false);
    }
    state.permits.push(now);
    return Promise.resolve(true);
  }
}
