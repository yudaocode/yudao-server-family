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
-- 应答丢失后重发：锁已在自己手里
if redis.call('GET', KEYS[2]) == ARGV[2] then
    redis.call('PEXPIRE', KEYS[2], ARGV[3])
    return 'ok'
end
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    local late = tonumber(ARGV[4])
    -- 尚早：返回还差的毫秒数，不占锁。late 为负时不判断迟到
    if fire > now then return (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000) end
    if late >= 0 and fire < now - late then return 'late' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
return 'busy'
`;
const MARK = `
-- 只有仍持有锁时才登记计划时刻，同时续租。
if redis.call('GET', KEYS[2]) ~= ARGV[2] then return 0 end
redis.call('SET', KEYS[1], ARGV[1])
return redis.call('PEXPIRE', KEYS[2], ARGV[3])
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
   * 认领：`ok`、`busy`、`duplicate`、`late`，或 Redis 时间距计划时刻还差的毫秒数（此时没有占锁）。overdue 为 true 时不判断迟到。
   *
   * 取得锁不等于登记：确定执行后由 mark 登记计划时刻，没有登记就释放的，其它实例仍可认领。没有应答（超时、断线）时脚本可能已经
   * 执行，可以重发；放弃时要 release，避免没人续租的锁挡住其它执行直到租约到期。
   */
  async claim(at: number | null, overdue = false) {
    const result = await this.redis.eval(CLAIM, {
      keys: this.keys,
      arguments: [
        at === null ? 'manual' : seconds(at),
        this.token,
        String(LEASE_MS),
        overdue ? '-1' : String(CLAIM_WINDOW_MS / 1000),
      ],
    });
    if (result === 'ok') this.timer = setInterval(() => void this.renew(), RENEW_MS).unref();
    return result;
  }

  /** 登记计划时刻，不晚于它的各次不再执行。返回 false 表示已失去锁、没有登记。没有应答时可以重发。 */
  async mark(at: number): Promise<boolean> {
    return (await this.redis.eval(MARK, { keys: this.keys, arguments: [seconds(at), this.token, String(LEASE_MS)] })) === 1;
  }

  /** 确认仍持有锁并续租；锁已不在自己手里时按失锁处理，返回 false。没有应答时可以重发。 */
  async extend(): Promise<boolean> {
    if ((await this.owner(String(LEASE_MS))) === 1) return !this.signal.aborted;
    this.lose();
    return false;
  }

  /** 同 extend，但没有应答时不能确认仍持有锁，也按失锁处理。 */
  async renew(): Promise<boolean> {
    try {
      return await this.extend();
    } catch (error) {
      this.lose(error);
      return false;
    }
  }

  private lose(err?: unknown): void {
    clearInterval(this.timer);
    if (!this.signal.aborted) {
      logger.warn({ jobId: String(this.job.id), handler: this.job.handlerName, err }, '定时任务失去租约，中止执行并停止重试');
      this.lost.abort();
    }
  }

  async release(): Promise<void> {
    clearInterval(this.timer);
    await this.owner('release');
  }

  private owner(action: string) {
    return this.redis.eval(OWNER, { keys: this.keys.slice(1), arguments: [this.token, action] });
  }
}

/** 计划时刻换成 Redis 里的秒数。 */
function seconds(millis: number): string {
  return String(Math.floor(millis / 1000));
}
