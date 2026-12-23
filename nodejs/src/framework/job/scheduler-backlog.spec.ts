/**
 * 积压的补触发：到点时处理器或集群锁被占用、任务暂停后恢复。用自动推进的假时钟，结果不受主机负载影响；期望取自 Quartz 2.5.2
 * 的实跑结果（错过的逐个补上，手动触发按先后排队）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { RedisClient } from '../redis/redis.js';
import { type JobDefinition, type JobLogWriter, JobScheduler } from './scheduler.js';

/** 整秒；下面的时刻都是相对它的毫秒数。 */
const START = Date.UTC(2026, 0, 5, 2, 0, 0);
const everySecond: JobDefinition = {
  id: 1n,
  handlerName: 'h',
  handlerParam: null,
  cronExpression: '* * * * * ?',
  retryCount: 0,
  retryInterval: 0,
};

const schedulers: JobScheduler[] = [];

beforeEach(() => {
  vi.useFakeTimers({ now: START });
  vi.setTimerTickMode('nextTimerAsync');
});

afterEach(async () => {
  await Promise.all(schedulers.splice(0).map((scheduler) => scheduler.stop(1_000)));
  vi.useRealTimers();
});

const sleepUntil = (at: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, START + at - Date.now()));

interface Run {
  /** 开始时刻，精确到 0.1 秒。 */
  at: number;
  manual: boolean;
}

/** 第一次执行用时 firstMs，之后立即结束。 */
function newScheduler(runs: Run[], firstMs = 0): JobScheduler {
  const logs: JobLogWriter = { createJobLog: () => Promise.resolve(1n), updateJobLogResult: () => Promise.resolve() };
  const scheduler = new JobScheduler(logs, 'Asia/Shanghai', [
    {
      name: 'h',
      execute: async (param) => {
        runs.push({ at: Math.floor((Date.now() - START) / 100) / 10, manual: param === 'manual' });
        if (runs.length === 1 && firstMs > 0) {
          await new Promise((resolve) => setTimeout(resolve, firstMs));
        }
        return null;
      },
    },
  ]);
  schedulers.push(scheduler);
  return scheduler;
}

describe('本地模式', () => {
  it('处理器忙 3.5 秒：错过的逐个补上，忙时的手动触发按先后排队', async () => {
    const runs: Run[] = [];
    const scheduler = newScheduler(runs, 3_500);
    scheduler.schedule(everySecond);
    await sleepUntil(2_500);
    scheduler.trigger({ ...everySecond, handlerParam: 'manual' });
    await sleepUntil(5_500);
    expect(runs.map((run) => run.at)).toEqual([1, 4.5, 4.5, 4.5, 4.5, 5]);
    expect(runs.map((run) => run.manual)).toEqual([false, false, true, false, false, false]);
  });

  it('空闲时暂停 10 秒再恢复：立即补上暂停期间错过的每一次，再按计划走', async () => {
    const runs: Run[] = [];
    const scheduler = newScheduler(runs);
    scheduler.schedule(everySecond);
    await sleepUntil(1_500);
    scheduler.pause(everySecond);
    await sleepUntil(11_500);
    expect(runs.map((run) => run.at)).toEqual([1]);
    scheduler.schedule(everySecond);
    await sleepUntil(12_500);
    expect(runs.map((run) => run.at)).toEqual([1, ...Array.from({ length: 10 }, () => 11.5), 12]);
  });
});

/** 按 cluster.ts 的脚本语义应答的 Redis，时间取同一个假时钟。marks 为依次登记的计划时刻（相对 START 的秒数）。 */
class FakeRedis {
  owner: string | null = 'holder';
  readonly marks: number[] = [];
  /** 接下来多少次续租没有应答（客户端 1 秒超时）。 */
  unanswered = 0;

  eval(_script: string, { arguments: args }: { arguments: string[] }): Promise<string | number> {
    if (args.length === 2 && args[1] !== 'release' && this.unanswered > 0) {
      this.unanswered--;
      return new Promise((_, reject) => setTimeout(() => reject(new Error('没有应答')), 1_000));
    }
    return Promise.resolve(this.reply(args));
  }

  private reply(args: string[]): string | number {
    if (args.length === 4) {
      const fire = Number(args[0]) - START / 1_000;
      const late = Number(args[3]);
      if (this.owner === args[1]) return 'ok';
      if (late >= 0 && fire < Math.floor((Date.now() - START) / 1_000) - late) return 'late';
      if ((this.marks.at(-1) ?? -1) >= fire) return 'duplicate';
      if (this.owner !== null) return 'busy';
      this.owner = args[1]!;
      return 'ok';
    }
    if (args.length === 3) {
      if (this.owner !== args[1]) return 0;
      this.marks.push(Number(args[0]) - START / 1_000);
      return 1;
    }
    if (this.owner !== args[0]) return 0;
    if (args[1] === 'release') this.owner = null;
    return 1;
  }
}

describe('集群模式', () => {
  it('锁被占用 20 秒，超过认领窗口：两个实例合起来把错过的每个时刻各补一次', async () => {
    const runs: Run[] = [];
    const redis = new FakeRedis();
    for (const scheduler of [newScheduler(runs), newScheduler(runs)]) {
      scheduler.enableCluster(redis as unknown as RedisClient, (job) => Promise.resolve(job), () => Promise.resolve(0));
      scheduler.schedule(everySecond);
    }
    await sleepUntil(20_500);
    expect(runs).toEqual([]);
    redis.owner = null;
    await sleepUntil(22_900);
    expect(redis.marks).toEqual(Array.from({ length: 22 }, (_, i) => i + 1));
    expect(runs).toHaveLength(22);
  });

  it('登记后确认锁时有一次没有应答：重发后照常执行，这一次不丢失', async () => {
    const runs: Run[] = [];
    const redis = new FakeRedis();
    redis.owner = null;
    redis.unanswered = 1;
    const scheduler = newScheduler(runs);
    scheduler.enableCluster(redis as unknown as RedisClient, (job) => Promise.resolve(job), () => Promise.resolve(0));
    scheduler.schedule(everySecond);
    await sleepUntil(2_900);
    expect(redis.marks).toEqual([1, 2]);
    expect(runs.map((run) => run.at)).toEqual([2.2, expect.any(Number)]);
  });

  it('确认锁时一直没有应答：超过认领窗口后按失锁处理，不执行；之后的触发照常', async () => {
    const runs: Run[] = [];
    const redis = new FakeRedis();
    redis.owner = null;
    redis.unanswered = Number.POSITIVE_INFINITY;
    const scheduler = newScheduler(runs);
    scheduler.enableCluster(redis as unknown as RedisClient, (job) => Promise.resolve(job), () => Promise.resolve(0));
    scheduler.schedule(everySecond);
    await sleepUntil(7_900);
    expect(runs).toEqual([]);
    redis.unanswered = 0;
    await sleepUntil(10_500);
    expect(redis.marks).toEqual(Array.from({ length: 10 }, (_, i) => i + 1));
    expect(runs).toHaveLength(9);
  });
});
