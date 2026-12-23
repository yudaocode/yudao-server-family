/**
 * 定时任务集群模式：认领脚本连本轮真实的 Redis，创建与修改连本轮的 MySQL 或 PostgreSQL。
 *
 * 两个「实例」在同一进程里各有自己的 JobScheduler / JobService（进程内的锁互不相干），共用 Redis 与数据库；没有启动两个应用
 * 进程，跨进程由 e2e/tests/test_job_cluster.py 覆盖。
 */
import type { DataSource } from 'typeorm';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { ZoneOffsets } from '../../src/framework/job/calendar.js';
import { JobCluster } from '../../src/framework/job/cluster.js';
import { type JobDefinition, type JobLogWriter, JobScheduler } from '../../src/framework/job/scheduler.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { JobRepository } from '../../src/infra/job/job.repository.js';
import { JobService } from '../../src/infra/job/job.service.js';
import { clock, connect, disconnect, exec, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

function definition(handlerName: string, extra: Partial<JobDefinition> = {}): JobDefinition {
  return { id: 1n, handlerName, handlerParam: null, cronExpression: '0 0 0 1 1 ? 2099', retryCount: 0, retryInterval: 0, ...extra };
}

const same = (job: JobDefinition): Promise<JobDefinition> => Promise.resolve(job);

async function redisMillis(): Promise<number> {
  const [seconds, micros] = (await resources.redis.sendCommand(['TIME'])) as [string, string];
  return Number(seconds) * 1000 + Math.floor(Number(micros) / 1000);
}

describe('认领脚本（真实 Redis）', () => {
  it('尚早返回还差的毫秒数，不写任何键；到点后可以认领', async () => {
    const { redis } = resources;
    const job = definition(`itClaimEarly${suffix()}`);
    const lease = new JobCluster(redis, same).lease(job);
    const at = Math.floor((await redisMillis()) / 1000) * 1000 + 2_000;
    const early = await lease.claim(at);
    expect(early).toBeTypeOf('number');
    expect(early as number).toBeGreaterThan(0);
    expect(early as number).toBeLessThanOrEqual(2_000);
    expect(await redis.keys(`job:{${job.handlerName}}:*`)).toEqual([]);
    await new Promise((resolve) => setTimeout(resolve, early as number));
    expect(await lease.claim(at)).toBe('ok');
    await lease.release();
  });

  it('迟到超过窗口返回 late，不写任何键；窗口内的同一时刻只认领一次，释放后也不能重复', async () => {
    const { redis } = resources;
    const job = definition(`itClaimOnce${suffix()}`);
    const cluster = new JobCluster(redis, same);
    const now = Math.floor((await redisMillis()) / 1000) * 1000;
    expect(await cluster.lease(job).claim(now - 10_000)).toBe('late');
    expect(await redis.keys(`job:{${job.handlerName}}:*`)).toEqual([]);
    const [a, b] = [cluster.lease(job), cluster.lease(job)];
    const results = await Promise.all([a.claim(now), b.claim(now)]);
    expect([...results].sort()).toEqual(['busy', 'ok']);
    const [winner, loser] = results[0] === 'ok' ? [a, b] : [b, a];
    // 没有登记就释放：其它实例仍可认领
    await winner.release();
    expect(await loser.claim(now)).toBe('ok');
    expect(await loser.mark(now)).toBe(true);
    expect(await winner.claim(now)).toBe('duplicate');
    await loser.release();
    expect(await cluster.lease(job).claim(now)).toBe('duplicate');
  });

  it('同一令牌重发认领仍是 ok；忙锁时不登记；失去锁后不能登记；overdue 不判断迟到', async () => {
    const { redis } = resources;
    const job = definition(`itClaimAgain${suffix()}`);
    const cluster = new JobCluster(redis, same);
    const [last, lock] = [`job:{${job.handlerName}}:1:last`, `job:{${job.handlerName}}:lock`];
    const old = Math.floor((await redisMillis()) / 1000) * 1000 - 3_600_000;
    const lease = cluster.lease(job);
    expect(await lease.claim(old)).toBe('late');
    expect(await lease.claim(old, true)).toBe('ok');
    expect(await lease.claim(old, true)).toBe('ok');
    expect(await cluster.lease(job).claim(old, true)).toBe('busy');
    expect(await redis.exists(last)).toBe(0);
    await redis.set(lock, 'other');
    expect(await lease.mark(old)).toBe(false);
    expect(await redis.exists(last)).toBe(0);
    await lease.release();
    await redis.del(lock);
  });

  it('锁被别人取走后续租失败并中止，释放不删别人的锁', async () => {
    const { redis } = resources;
    const job = definition(`itClaimLost${suffix()}`);
    const lease = new JobCluster(redis, same).lease(job);
    expect(await lease.claim(null)).toBe('ok');
    const lock = `job:{${job.handlerName}}:lock`;
    await redis.set(lock, 'other');
    expect(await lease.renew()).toBe(false);
    expect(lease.signal.aborted).toBe(true);
    await lease.release();
    expect(await redis.get(lock)).toBe('other');
    await redis.del(lock);
  });
});

describe('两个实例的调度', () => {
  const schedulers: JobScheduler[] = [];

  afterEach(async () => {
    vi.restoreAllMocks();
    await Promise.all(schedulers.splice(0).map((scheduler) => scheduler.stop(1_000)));
  });

  function instance(
    name: string,
    runs: string[],
    latest: (job: JobDefinition) => Promise<JobDefinition | null>,
    redis = resources.redis,
  ): JobScheduler {
    const logs: JobLogWriter = { createJobLog: () => Promise.resolve(1n), updateJobLogResult: () => Promise.resolve() };
    const scheduler = new JobScheduler(logs, 'Asia/Shanghai', [
      {
        name,
        execute: (param) => {
          runs.push(param ?? '');
          return Promise.resolve(null);
        },
      },
    ]);
    scheduler.enableCluster(redis, latest, () => Promise.resolve(0));
    schedulers.push(scheduler);
    return scheduler;
  }

  it('本机时钟快 2 秒：同一时刻仍由其中一个实例执行一次，且不早于 Redis 的计划时刻', async () => {
    const handler = `itClockAhead${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    // 两个实例的时钟都比 Redis 快约 2 秒
    const skew = (await redisMillis()) - Date.now() + 2_000;
    const real = Date.now.bind(Date);
    vi.spyOn(Date, 'now').mockImplementation(() => real() + skew);
    const at = Math.floor(Date.now() / 1000) * 1000 + 1_000;
    a.scheduleFirst(definition(handler), at);
    b.scheduleFirst(definition(handler), at);
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 6_000, interval: 20 });
    expect(await redisMillis()).toBeGreaterThanOrEqual(at);
    await new Promise((resolve) => setTimeout(resolve, 1_200));
    expect(runs).toHaveLength(1);
  });

  it('到点时上次还没执行完：锁释放后由其中一个实例执行一次', async () => {
    const handler = `itBlocked${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    const holder = new JobCluster(resources.redis, same).lease(definition(handler));
    expect(await holder.claim(null)).toBe('ok');
    const at = Math.floor((await redisMillis()) / 1000) * 1000;
    a.scheduleFirst(definition(handler), at);
    b.scheduleFirst(definition(handler), at);
    // 等过迟到窗口（5 秒）
    await new Promise((resolve) => setTimeout(resolve, 6_000));
    expect(runs).toEqual([]);
    await holder.release();
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 3_000, interval: 20 });
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(runs).toHaveLength(1);
  }, 15_000);

  it('每秒任务等锁 12 秒，超过迟到窗口：放锁后错过的每个时刻恰好执行一次', async () => {
    const handler = `itBacklog${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    const everySecond = definition(handler, { cronExpression: '* * * * * ?' });
    const holder = new JobCluster(resources.redis, same).lease(definition(handler));
    expect(await holder.claim(null)).toBe('ok');
    const first = Math.floor((await redisMillis()) / 1000) + 1;
    for (const scheduler of [a, b]) scheduler.scheduleFirst(everySecond, first * 1000);
    await new Promise((resolve) => setTimeout(resolve, 12_000));
    expect(runs).toEqual([]);
    await holder.release();
    await vi.waitFor(() => expect(runs.length).toBeGreaterThanOrEqual(11), { timeout: 10_000, interval: 20 });
    for (const scheduler of [a, b]) scheduler.pause(everySecond);
    await new Promise((resolve) => setTimeout(resolve, 500)); // 已登记的执行完
    const last = Number(await resources.redis.get(`job:{${handler}}:1:last`));
    expect(runs).toHaveLength(last - first + 1);
  }, 40_000);

  it('等锁的实例中途退出：由其它实例执行，这一次不丢失', async () => {
    const handler = `itWaiterExit${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    const holder = new JobCluster(resources.redis, same).lease(definition(handler));
    expect(await holder.claim(null)).toBe('ok');
    const at = Math.floor((await redisMillis()) / 1000) * 1000;
    a.scheduleFirst(definition(handler), at);
    await new Promise((resolve) => setTimeout(resolve, 500)); // a 先到，已在等锁
    b.scheduleFirst(definition(handler), at);
    await new Promise((resolve) => setTimeout(resolve, 500));
    await a.stop(1_000);
    await holder.release();
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 3_000, interval: 20 });
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(runs).toHaveLength(1);
  });

  it('暂停数秒后两个实例同时处理恢复：错过的每个时刻恰好执行一次', async () => {
    const handler = `itResumeBoth${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    const everySecond = definition(handler, { cronExpression: '* * * * * ?' });
    const first = Math.floor((await redisMillis()) / 1000) + 1;
    for (const scheduler of [a, b]) {
      scheduler.scheduleFirst(everySecond, first * 1000);
      scheduler.pause(everySecond);
    }
    await new Promise((resolve) => setTimeout(resolve, 8_000));
    a.schedule(everySecond, true);
    b.schedule(everySecond, true);
    await vi.waitFor(() => expect(runs.length).toBeGreaterThanOrEqual(8), { timeout: 5_000, interval: 20 });
    for (const scheduler of [a, b]) scheduler.pause(everySecond);
    await new Promise((resolve) => setTimeout(resolve, 500)); // 已登记的执行完
    const last = Number(await resources.redis.get(`job:{${handler}}:1:last`));
    expect(runs).toHaveLength(last - first + 1);
  }, 25_000);

  it('暂停期间错过、超出迟到窗口后恢复：由处理请求的实例补一次，其它实例不重复', async () => {
    const handler = `itResume${suffix()}`;
    const runs: string[] = [];
    const [a, b] = [instance(handler, runs, same), instance(handler, runs, same)];
    const at = Math.floor((await redisMillis()) / 1000) * 1000 + 1_000;
    for (const scheduler of [a, b]) {
      scheduler.scheduleFirst(definition(handler), at);
      scheduler.pause(definition(handler));
    }
    await new Promise((resolve) => setTimeout(resolve, 7_500));
    expect(runs).toEqual([]);
    a.schedule(definition(handler), true);
    b.schedule(definition(handler));
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 3_000, interval: 20 });
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(runs).toHaveLength(1);
  }, 20_000);

  it('Redis 已认领但应答丢失：照常执行一次并释放锁，不等租约到期', async () => {
    const handler = `itLostReply${suffix()}`;
    const runs: string[] = [];
    let drop = true;
    const lossy = {
      eval: async (...args: Parameters<RedisClient['eval']>) => {
        const reply = await resources.redis.eval(...args);
        if (drop) {
          drop = false;
          throw new Error('受控故障：脚本已执行，应答丢失');
        }
        return reply;
      },
    } as unknown as RedisClient;
    const scheduler = instance(handler, runs, same, lossy);
    scheduler.scheduleFirst(definition(handler), Math.floor((await redisMillis()) / 1000) * 1000);
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 3_000, interval: 20 });
    await vi.waitFor(async () => expect(await resources.redis.exists(`job:{${handler}}:lock`)).toBe(0), {
      timeout: 3_000,
      interval: 20,
    });
    expect(runs).toHaveLength(1);
  });

  it('持有旧定义的实例先认领：按库里的新定义执行，这次触发不丢失', async () => {
    const handler = `itStaleJob${suffix()}`;
    const runs: string[] = [];
    const current = definition(handler, { handlerParam: 'new' });
    const latest = (): Promise<JobDefinition> => Promise.resolve(current);
    const [stale, fresh] = [instance(handler, runs, latest), instance(handler, runs, latest)];
    const at = Math.floor((await redisMillis()) / 1000) * 1000;
    stale.scheduleFirst(definition(handler, { handlerParam: 'old' }), at);
    fresh.scheduleFirst(current, at);
    await vi.waitFor(() => expect(runs).toHaveLength(1), { timeout: 3_000, interval: 20 });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(runs).toEqual(['new']);
  });
});

describe('两个实例并发创建、修改同名任务', () => {
  async function newService(): Promise<{ service: JobService; scheduled: string[] }> {
    const scheduled: string[] = [];
    const scheduler = {
      enableCluster: () => undefined,
      hasHandler: () => true,
      zoneOffsets: () => ZoneOffsets.of('Asia/Shanghai'),
      scheduleFirst: (job: JobDefinition) => {
        scheduled.push(job.handlerName);
        return true;
      },
      schedule: () => true,
      matches: () => true,
      remove: () => undefined,
      unschedule: () => undefined,
      pause: () => undefined,
      knownIds: () => [],
    } as unknown as JobScheduler;
    const service = new JobService(resources.dataSource, new JobRepository(), clock, scheduler);
    await service.start(resources.redis);
    return { service, scheduled };
  }

  const request = (handlerName: string, id: bigint | null = null) =>
    ({
      id,
      name: handlerName,
      handlerName,
      handlerParam: '',
      cronExpression: '0 0 1 * * ?',
      retryCount: 0,
      retryInterval: 0,
      monitorTimeout: 0,
    }) as never;

  async function count(handlerName: string): Promise<number> {
    const [row] = await exec<{ c: unknown }[]>(resources.dataSource, 'SELECT COUNT(*) AS c FROM infra_job WHERE handler_name = ?', [handlerName]);
    return Number(row!.c);
  }

  function expectOneWinner(results: PromiseSettledResult<unknown>[]): void {
    expect(results.filter((result) => result.status === 'fulfilled')).toHaveLength(1);
    const failed = results.find((result) => result.status === 'rejected');
    expect(failed?.reason).toMatchObject({ name: 'ServiceException', code: 1_001_001_001 });
  }

  it('同名创建只有一个成功，另一个返回处理器已存在，只调度一次', async () => {
    const [a, b] = [await newService(), await newService()];
    for (let round = 0; round < 10; round++) {
      const handler = `itSameName${suffix()}`;
      const results = await Promise.allSettled([a.service.createJob(1n, request(handler)), b.service.createJob(1n, request(handler))]);
      expectOneWinner(results);
      expect(await count(handler)).toBe(1);
      expect([...a.scheduled, ...b.scheduled].filter((name) => name === handler)).toHaveLength(1);
    }
  });

  it('没有系统内置配置、配置都已逻辑删除时仍能加锁；表里没有数据时报错', async () => {
    const runner = resources.dataSource.createQueryRunner();
    await runner.startTransaction('READ COMMITTED');
    try {
      const repository = new JobRepository();
      await runner.query('UPDATE infra_config SET type = 2, deleted = 1');
      await expect(repository.lockJobWrites(runner.manager)).resolves.toBeUndefined();
      await runner.query('DELETE FROM infra_config');
      await expect(repository.lockJobWrites(runner.manager)).rejects.toThrow('infra_config 没有任何数据');
    } finally {
      await runner.rollbackTransaction();
      await runner.release();
    }
  });

  it('两个任务同时改成同一个处理器名，只有一个成功', async () => {
    const [a, b] = [await newService(), await newService()];
    for (let round = 0; round < 10; round++) {
      const target = `itRename${suffix()}`;
      const first = await a.service.createJob(1n, request(`${target}A`));
      const second = await b.service.createJob(1n, request(`${target}B`));
      const results = await Promise.allSettled([
        a.service.updateJob(1n, request(target, first)),
        b.service.updateJob(1n, request(target, second)),
      ]);
      expectOneWinner(results);
      expect(await count(target)).toBe(1);
    }
  });
});
