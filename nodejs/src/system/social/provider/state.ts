/**
 * 授权 state 的存取（JustAuth AuthStateCache 的 Redis 版）。绑定值为「租户:用户类型:平台:社交客户端编号」，
 * consume 只在值与 binding 一致时删除并返回 true，不一致时既不通过也不消耗。
 */
import type { RedisClient } from '../../../framework/redis/redis.js';

/** 缓存键前缀与有效期（yaml justauth.cache.prefix、timeout: 24h）。 */
export const STATE_KEY_PREFIX = 'social_auth_state:';
export const STATE_TTL_SECONDS = 24 * 60 * 60;

export interface StateStore {
  save(state: string, binding: string): Promise<void>;
  consume(state: string, binding: string): Promise<boolean>;
}

/** 原子比较并删除：并发的同一 state 只有一个请求取到。 */
const CONSUME_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end";

export class RedisStateStore implements StateStore {
  constructor(private readonly redis: RedisClient) {}

  async save(state: string, binding: string): Promise<void> {
    await this.redis.set(STATE_KEY_PREFIX + state, binding, { expiration: { type: 'EX', value: STATE_TTL_SECONDS } });
  }

  async consume(state: string, binding: string): Promise<boolean> {
    const deleted = await this.redis.eval(CONSUME_SCRIPT, { keys: [STATE_KEY_PREFIX + state], arguments: [binding] });
    return Number(deleted) === 1;
  }
}
