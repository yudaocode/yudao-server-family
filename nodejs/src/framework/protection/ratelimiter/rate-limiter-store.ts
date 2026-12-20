/**
 * 限流 Redis DAO，对应 Java RateLimiterRedisDAO（Redisson RRateLimiter，RateType.OVERALL）。
 *
 * Key 格式照 Java：`rate_limiter:{key}` 是配置哈希（rate、interval 毫秒、type=0 OVERALL）；
 * 已放行的令牌放在 `{rate_limiter:{key}}:permits` 有序集合（分数为放行时刻毫秒，花括号是 Redisson 的哈希标签，保证集群同槽）。
 *
 * 与 Redisson 的对应（Redisson 内部 Lua 不可逐位复制，这里按同一语义重写，整个流程在一个 Lua 里原子执行）：
 *   - 配置不存在：写入配置并把过期时间设为窗口长度（Java：trySetRate + expire(duration)）。
 *   - 配置存在且 rate、interval 相同：沿用（Java 的第 2 步）。
 *   - 配置存在但不同：清掉已放行记录、写入新配置并重设过期时间（Java：setRate + expire）。
 *   - 获取 1 个令牌：先释放窗口外（<= now - interval）的记录，窗口内记录数 < count 则放行并记录；与 Redisson OVERALL 的
 *     滑动窗口记账等价。窗口内放行数达到 count 即拒绝。
 *   - 过期时间只在配置创建、重设时设置，不随放行刷新（Java 同：expire 只在上面两处调用），所以窗口长度后整个限流器重置。
 * 差异：Redisson 另有 `{name}:value` 计数键，这里用有序集合的基数代替，不再单独维护；放行记录的成员是随机串，不是 struct.pack。
 */
import { randomUUID } from 'node:crypto';

import { toSeconds, type TimeUnit } from '../time-unit.js';

const RATE_LIMITER = 'rate_limiter:';

/** 限流存储：放行返回 true，超限返回 false。 */
export interface RateLimiterStore {
  tryAcquire(key: string, count: number, time: number, timeUnit: TimeUnit): Promise<boolean>;
}

export const RATE_LIMITER_STORE = Symbol('RATE_LIMITER_STORE');

/** KEYS：配置哈希、放行记录；ARGV：count、窗口毫秒、当前毫秒、本次放行记录的成员。返回 1 放行，0 拒绝。 */
export const RATE_LIMITER_SCRIPT = `
local rate = redis.call('hget', KEYS[1], 'rate')
local interval = redis.call('hget', KEYS[1], 'interval')
local typ = redis.call('hget', KEYS[1], 'type')
local count = tonumber(ARGV[1])
local windowMs = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
if rate == false or interval == false or typ == false then
  redis.call('hset', KEYS[1], 'rate', ARGV[1], 'interval', ARGV[2], 'type', '0')
  redis.call('pexpire', KEYS[1], ARGV[2])
  redis.call('pexpire', KEYS[2], ARGV[2])
elseif typ ~= '0' or tonumber(rate) ~= count or tonumber(interval) ~= windowMs then
  redis.call('del', KEYS[2])
  redis.call('hset', KEYS[1], 'rate', ARGV[1], 'interval', ARGV[2], 'type', '0')
  redis.call('pexpire', KEYS[1], ARGV[2])
end
redis.call('zremrangebyscore', KEYS[2], 0, now - windowMs)
if redis.call('zcard', KEYS[2]) >= count then
  return 0
end
redis.call('zadd', KEYS[2], now, ARGV[4])
local ttl = redis.call('pttl', KEYS[1])
if ttl > 0 then
  redis.call('pexpire', KEYS[2], ttl)
end
return 1
`;

/** 需要的 Redis 能力：node-redis 客户端满足。 */
export interface ScriptRedis {
  eval(script: string, options: { keys: string[]; arguments: string[] }): Promise<unknown>;
}

export function rateLimiterRedisKey(key: string): string {
  return `${RATE_LIMITER}${key}`;
}

export class RedisRateLimiterStore implements RateLimiterStore {
  constructor(
    private readonly redis: ScriptRedis,
    private readonly now: () => number = Date.now,
    private readonly newMember: () => string = randomUUID,
  ) {}

  async tryAcquire(key: string, count: number, time: number, timeUnit: TimeUnit): Promise<boolean> {
    const name = rateLimiterRedisKey(key);
    // Java：rateInterval = timeUnit.toSeconds(time)，Duration.ofSeconds；配置里的 interval 为毫秒
    const intervalMs = toSeconds(time, timeUnit) * 1000;
    const result = await this.redis.eval(RATE_LIMITER_SCRIPT, {
      keys: [name, `{${name}}:permits`],
      arguments: [String(count), String(intervalMs), String(this.now()), this.newMember()],
    });
    return Number(result) === 1;
  }
}
