import { randomUUID } from 'node:crypto';
import type { RedisClient } from '../redis/redis.js';
import type { JobDefinition } from './scheduler.js';

const CLAIM = `
-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local now = tonumber(redis.call('TIME')[1])
    local fire = tonumber(ARGV[1])
    if fire > now or fire < now - tonumber(ARGV[4]) then return 'outside' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
    redis.call('SET', KEYS[1], ARGV[1])
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
return 'busy'
`;
const OWNER = `
-- 不续租或删除其他实例后来取得的锁。
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == 'release' then return redis.call('DEL', KEYS[1]) end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
`;
const TTL = '30000';

export class JobCluster {
  constructor(private readonly redis: RedisClient, readonly current: (job: JobDefinition, manual: boolean) => Promise<boolean>) {}
  lease(job: JobDefinition): Lease {
    return new Lease(this.redis, job);
  }
}

/** 一次执行及其所有重试共用一个令牌，手动触发不写计划时刻。 */
export class Lease {
  private readonly token = randomUUID();
  private readonly lost = new AbortController();
  readonly signal = this.lost.signal;
  private readonly keys: string[];
  private timer?: NodeJS.Timeout;

  constructor(private readonly redis: RedisClient, job: JobDefinition) {
    const prefix = 'job:{' + job.handlerName + '}:';
    this.keys = [prefix + String(job.id) + ':last', prefix + 'lock'];
  }

  async claim(at: number | null) {
    const fire = at === null ? 'manual' : String(Math.floor(at / 1000));
    const result = await this.redis.eval(CLAIM, { keys: this.keys, arguments: [fire, this.token, TTL, '5'] });
    if (result === 'ok') this.timer = setInterval(() => void this.renew(), 10000).unref();
    return result;
  }

  async renew(): Promise<boolean> {
    try {
      if (await this.owner(TTL) === 1) return true;
    } catch {
      // Redis 不可用时也按失锁处理。
    }
    clearInterval(this.timer);
    this.lost.abort();
    return false;
  }

  async release(): Promise<void> {
    clearInterval(this.timer);
    await this.owner('release');
  }

  private owner(action: string) {
    return this.redis.eval(OWNER, { keys: this.keys.slice(1), arguments: [this.token, action] });
  }
}
