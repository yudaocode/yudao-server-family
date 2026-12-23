import { randomUUID } from 'node:crypto';

import { getLogger } from '../config/logger.js';
import type { RedisClient } from '../redis/redis.js';
import type { JobDefinition } from './scheduler.js';

const logger = getLogger('job');

/** 计划时刻与 Redis 时间允许相差的上限：迟到超过它不补跑，提前时最多等这么久。 */
export const CLAIM_WINDOW_MS = 5_000;
const LEASE_MS = 30_000;
const RENEW_MS = 10_000;

const CLAIM = `
-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    -- 尚早：返回还差的毫秒数，不写任何键
    if fire > now then return (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000) end
    if fire < now - tonumber(ARGV[4]) then return 'late' end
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

/** 取得租约后按库复核：返回这次应执行的定义，任务已删除或（自动触发时）已暂停返回 null。 */
export type LatestJob = (job: JobDefinition, manual: boolean) => Promise<JobDefinition | null>;

export class JobCluster {
  constructor(private readonly redis: RedisClient, readonly latest: LatestJob) {}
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

  constructor(private readonly redis: RedisClient, private readonly job: JobDefinition) {
    const prefix = 'job:{' + job.handlerName + '}:';
    this.keys = [prefix + String(job.id) + ':last', prefix + 'lock'];
  }

  /**
   * 认领：`ok`、`busy`、`duplicate`、`late`，或 Redis 时间距计划时刻还差的毫秒数（此时没有占锁）。
   *
   * 应答丢失（超时、断线）时脚本可能已经执行：按 recover 的结果继续，不能确定时抛出原来的错误。
   */
  async claim(at: number | null) {
    const fire = at === null ? 'manual' : String(Math.floor(at / 1000));
    let result;
    try {
      result = await this.redis.eval(CLAIM, {
        keys: this.keys,
        arguments: [fire, this.token, String(LEASE_MS), String(CLAIM_WINDOW_MS / 1000)],
      });
    } catch (error) {
      result = await this.recover();
      if (result === null) throw error;
    }
    if (result === 'ok') this.timer = setInterval(() => void this.renew(), RENEW_MS).unref();
    return result;
  }

  /**
   * 认领没有应答时按令牌查锁：在自己手里返回 `ok`（同时续租），不在返回 null。查询也没有应答时释放，避免没人续租的锁挡住其它
   * 执行直到租约到期；释放掉的确实是自己的锁，说明计划时刻已经登记，返回 `busy` 重新取锁。
   */
  private async recover(): Promise<'ok' | 'busy' | null> {
    try {
      return (await this.owner(String(LEASE_MS))) === 1 ? 'ok' : null;
    } catch {
      const released = await this.owner('release').catch(() => 0);
      return released === 1 ? 'busy' : null;
    }
  }

  /** 计划时刻 at（或更晚的）是否已有实例登记。 */
  async registered(at: number): Promise<boolean> {
    return Number((await this.redis.get(this.keys[0]!)) ?? '-1') >= Math.floor(at / 1000);
  }

  async renew(): Promise<boolean> {
    try {
      if (await this.owner(String(LEASE_MS)) === 1) return true;
    } catch {
      // Redis 不可用时不能确认仍持有锁，按失锁处理。
    }
    clearInterval(this.timer);
    if (!this.signal.aborted) {
      logger.warn({ jobId: String(this.job.id), handler: this.job.handlerName }, '定时任务失去租约，中止执行并停止重试');
      this.lost.abort();
    }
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
