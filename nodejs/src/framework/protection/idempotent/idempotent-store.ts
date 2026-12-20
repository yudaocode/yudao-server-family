/**
 * 幂等 Redis DAO，对应 Java IdempotentRedisDAO：Key 为 `idempotent:{key}`，值为空串，SET NX PX 加锁，异常时 DEL。
 */
import { toMillis, type TimeUnit } from '../time-unit.js';

const IDEMPOTENT = 'idempotent:';

export interface IdempotentStore {
  /** SET key "" NX PX：设置成功返回 true，Key 已存在返回 false。 */
  setIfAbsent(key: string, timeout: number, timeUnit: TimeUnit): Promise<boolean>;
  delete(key: string): Promise<void>;
}

export const IDEMPOTENT_STORE = Symbol('IDEMPOTENT_STORE');

/** 需要的 Redis 能力：node-redis 客户端满足。 */
export interface KeyValueRedis {
  set(key: string, value: string, options: { condition: 'NX'; expiration: { type: 'PX'; value: number } }): Promise<unknown>;
  del(key: string): Promise<unknown>;
}

export function idempotentRedisKey(key: string): string {
  return `${IDEMPOTENT}${key}`;
}

export class RedisIdempotentStore implements IdempotentStore {
  constructor(private readonly redis: KeyValueRedis) {}

  async setIfAbsent(key: string, timeout: number, timeUnit: TimeUnit): Promise<boolean> {
    const reply = await this.redis.set(idempotentRedisKey(key), '', {
      condition: 'NX',
      expiration: { type: 'PX', value: toMillis(timeout, timeUnit) },
    });
    return reply === 'OK';
  }

  async delete(key: string): Promise<void> {
    await this.redis.del(idempotentRedisKey(key));
  }
}
