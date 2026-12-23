import { afterEach, describe, expect, it } from 'vitest';

import type { RedisClient } from '../redis/redis.js';
import { type JobDefinition, type JobHandler, type JobLogWriter, JobScheduler, rootCauseMessage } from './scheduler.js';

interface LogRow {
  id: bigint;
  jobId: bigint;
  handlerName: string;
  handlerParam: string | null;
  executeIndex: number;
  status: 'RUNNING' | 'SUCCESS' | 'FAILURE';
  result: string | null;
}

class MemoryLogs implements JobLogWriter {
  readonly rows: LogRow[] = [];
  failCreate = false;

  createJobLog(
    jobId: bigint,
    _beginTime: Date,
    handlerName: string,
    handlerParam: string | null,
    executeIndex: number,
  ): Promise<bigint> {
    if (this.failCreate) {
      return Promise.reject(new Error('数据库不可用'));
    }
    const id = BigInt(this.rows.length + 1);
    this.rows.push({ id, jobId, handlerName, handlerParam, executeIndex, status: 'RUNNING', result: null });
    return Promise.resolve(id);
  }

  updateJobLogResult(logId: bigint, _end: Date, _duration: number, success: boolean, result: string | null): Promise<void> {
    const row = this.rows.find((r) => r.id === logId);
    if (row) {
      row.status = success ? 'SUCCESS' : 'FAILURE';
      if (result !== null) {
        row.result = result;
      }
    }
    return Promise.resolve();
  }
}

/** 可控的处理器：每次执行按 outcomes 依次返回结果或抛错，gate 不为空时等待放行。 */
class TestHandler implements JobHandler {
  calls = 0;
  gate: Promise<void> | null = null;
  lastSignal: AbortSignal | null = null;

  constructor(
    readonly name: string,
    private readonly outcomes: (string | null | Error)[] = ['ok'],
  ) {}

  async execute(_param: string | null, signal: AbortSignal): Promise<string | null> {
    this.calls++;
    this.lastSignal = signal;
    if (this.gate) {
      await this.gate;
    }
    const outcome = this.outcomes[Math.min(this.calls - 1, this.outcomes.length - 1)] ?? null;
    if (outcome instanceof Error) {
      throw outcome;
    }
    return outcome;
  }
}

function definition(id: number, handlerName: string, extra: Partial<JobDefinition> = {}): JobDefinition {
  return {
    id: BigInt(id),
    handlerName,
    handlerParam: null,
    cronExpression: '0 0 0 1 1 ? 2099',
    retryCount: 0,
    retryInterval: 0,
    ...extra,
  };
}

async function until(check: () => boolean, timeoutMs = 3000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!check()) {
    if (Date.now() > deadline) {
      throw new Error('等待超时');
    }
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

function deferred(): { promise: Promise<void>; resolve: () => void } {
  let resolve!: () => void;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

/**
 * 按顺序应答脚本调用的 Redis，应答用完后不再应答。actions 记录每次调用：claim（不判断迟到的为 claim-overdue）、mark、renew、
 * release；fires 记录认领与登记的计划时刻（秒）。
 */
function scripted(...replies: (string | number | Error)[]): {
  redis: RedisClient;
  replies: (string | number | Error)[];
  actions: string[];
  fires: string[];
} {
  const actions: string[] = [];
  const fires: string[] = [];
  const redis = {
    eval: (_script: string, { arguments: args }: { arguments: string[] }) => {
      if (args.length === 4) {
        actions.push(args[3] === '-1' ? 'claim-overdue' : 'claim');
        fires.push(args[0]!);
      } else if (args.length === 3) {
        actions.push('mark');
        fires.push(args[0]!);
      } else {
        actions.push(args[1] === 'release' ? 'release' : 'renew');
      }
      const reply = replies.shift();
      return reply instanceof Error ? Promise.reject(reply) : Promise.resolve(reply);
    },
  } as unknown as RedisClient;
  return { redis, replies, actions, fires };
}

/** 库里的任务没有变化。 */
const sameJob = (job: JobDefinition): Promise<JobDefinition> => Promise.resolve(job);

const schedulers: JobScheduler[] = [];

function newScheduler(logs: JobLogWriter, ...handlers: JobHandler[]): JobScheduler {
  const scheduler = new JobScheduler(logs, 'Asia/Shanghai', handlers);
  schedulers.push(scheduler);
  return scheduler;
}

afterEach(async () => {
  await Promise.all(schedulers.splice(0).map((s) => s.stop(1000)));
});

describe('JobScheduler', () => {
  it('Redis 认领后失锁，停止执行和重试', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const { redis, replies } = scripted('ok', 1, 0, 0);
    scheduler.enableCluster(redis, sameJob, () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h', { retryCount: 3 }), Date.now() - 1);
    await until(() => replies.length === 0);
    expect(handler.calls).toBe(0);
    expect(logs.rows.map((row) => row.status)).toEqual(['FAILURE']);
  });

  it('本机时钟快于 Redis：按差值等到点再认领，只执行一次', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const { redis, replies } = scripted(40, 20, 'ok', 1, 1, 1);
    scheduler.enableCluster(redis, sameJob, () => Promise.resolve(0));
    const begin = Date.now();
    scheduler.scheduleFirst(definition(1, 'h'), begin - 1);
    await until(() => replies.length === 0);
    expect(Date.now() - begin).toBeGreaterThanOrEqual(55);
    expect(handler.calls).toBe(1);
    expect(logs.rows.map((row) => row.status)).toEqual(['SUCCESS']);
  });

  it('本机时钟快于 Redis 超出窗口，或计划时刻已过期：放弃本次，不执行、不再认领', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const { redis, replies } = scripted(5_001, 'late', 'ok');
    scheduler.enableCluster(redis, sameJob, () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
    await until(() => replies.length === 2);
    scheduler.scheduleFirst(definition(2, 'h'), Date.now() - 1);
    await until(() => replies.length === 1);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(replies).toEqual(['ok']);
    expect(handler.calls).toBe(0);
    expect(logs.rows).toEqual([]);
  });

  it('等到点期间停机，不再认领', async () => {
    const handler = new TestHandler('h');
    const scheduler = newScheduler(new MemoryLogs(), handler);
    const { redis, replies } = scripted(3_000, 'ok');
    scheduler.enableCluster(redis, sameJob, () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
    await until(() => replies.length === 1);
    expect(await scheduler.stop(500)).toBe(true);
    expect(replies).toEqual(['ok']);
    expect(handler.calls).toBe(0);
  });

  it('认领后任务已被其它实例修改：新定义仍在这一刻触发时按新定义执行，否则不执行、不登记', async () => {
    const at = Math.floor(Date.now() / 1000) * 1000;
    const run = async (latest: JobDefinition | null): Promise<LogRow[]> => {
      const logs = new MemoryLogs();
      const scheduler = newScheduler(logs, new TestHandler('h'), new TestHandler('other'));
      const { redis, actions } = scripted('ok', 1, 1, 1);
      scheduler.enableCluster(redis, () => Promise.resolve(latest), () => Promise.resolve(0));
      scheduler.scheduleFirst(definition(1, 'h', { handlerParam: 'old' }), at);
      await until(() => actions.includes('release'));
      expect(actions).toEqual(logs.rows.length > 0 ? ['claim', 'mark', 'renew', 'release'] : ['claim', 'release']);
      return logs.rows;
    };
    expect(await run(definition(1, 'h', { handlerParam: 'new' }))).toMatchObject([{ handlerParam: 'new', status: 'SUCCESS' }]);
    expect(await run(definition(1, 'h', { handlerParam: 'new', cronExpression: '* * * * * ?' }))).toMatchObject([
      { handlerParam: 'new', status: 'SUCCESS' },
    ]);
    expect(await run(definition(1, 'h', { cronExpression: '0 0 0 1 1 ? 2098' }))).toEqual([]);
    expect(await run(definition(1, 'h', { cronExpression: 'bad' }))).toEqual([]);
    expect(await run(definition(1, 'other'))).toEqual([]);
    expect(await run(null)).toEqual([]);
  });

  it('不再触发或表达式不正确的定义记住结论，定义改变后重新调度', () => {
    const scheduler = newScheduler(new MemoryLogs(), new TestHandler('h'));
    const exhausted = definition(1, 'h', { cronExpression: '0 0 0 1 1 ? 2020' });
    expect(scheduler.matches(exhausted)).toBe(false);
    expect(scheduler.schedule(exhausted)).toBe(false);
    expect(scheduler.matches({ ...exhausted })).toBe(true);
    expect(scheduler.knownIds()).toEqual([1n]);
    expect(scheduler.schedule(definition(2, 'h', { cronExpression: 'bad' }))).toBe(false);
    expect(scheduler.matches(definition(2, 'h', { cronExpression: 'bad' }))).toBe(true);
    const changed = definition(1, 'h');
    expect(scheduler.matches(changed)).toBe(false);
    expect(scheduler.schedule(changed)).toBe(true);
    expect(scheduler.scheduledIds()).toEqual([1n]);
    scheduler.remove(1n);
    scheduler.remove(2n);
    expect(scheduler.knownIds()).toEqual([]);
  });

  it('手动触发排队后重新核对任务，已删除的任务不执行', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const { redis, replies } = scripted('busy', 'ok', 1);
    scheduler.enableCluster(redis, () => Promise.resolve(null), () => Promise.resolve(0));
    scheduler.trigger(definition(1, 'h'));
    await until(() => replies.length === 0);
    expect(handler.calls).toBe(0);
    expect(logs.rows).toEqual([]);
  });

  it('失败按重试次数重试，每次尝试写一条日志，execute_index 从 1 递增', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h', [new Error('第一次失败'), new Error('第二次失败'), 'done']);
    const scheduler = newScheduler(logs, handler);
    scheduler.scheduleFirst(definition(1, 'h', { retryCount: 3, retryInterval: 10 }), Date.now() - 1);
    await until(() => logs.rows.length === 3 && logs.rows[2]?.status === 'SUCCESS');
    expect(logs.rows.map((r) => [r.executeIndex, r.status, r.result])).toEqual([
      [1, 'FAILURE', '第一次失败'],
      [2, 'FAILURE', '第二次失败'],
      [3, 'SUCCESS', 'done'],
    ]);
  });

  it('重试次数用完即停止', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h', [new Error('一直失败')]);
    const scheduler = newScheduler(logs, handler);
    scheduler.scheduleFirst(definition(1, 'h', { retryCount: 1 }), Date.now() - 1);
    await until(() => logs.rows.length === 2 && logs.rows[1]?.status === 'FAILURE');
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(handler.calls).toBe(2);
  });

  it('结果为 null 时不写，失败取最内层 cause 的消息', async () => {
    const logs = new MemoryLogs();
    const nullHandler = new TestHandler('n', [null]);
    const failing = new TestHandler('f', [new Error('外层', { cause: new Error('根因') })]);
    const scheduler = newScheduler(logs, nullHandler, failing);
    scheduler.trigger(definition(1, 'n'));
    scheduler.trigger(definition(2, 'f'));
    await until(() => logs.rows.length === 2 && logs.rows.every((r) => r.status !== 'RUNNING'));
    expect(logs.rows.find((r) => r.jobId === 1n)).toMatchObject({ status: 'SUCCESS', result: null });
    expect(logs.rows.find((r) => r.jobId === 2n)).toMatchObject({ status: 'FAILURE', result: '根因' });
    expect(rootCauseMessage('文本')).toBe('文本');
  });

  it('处理器未登记时写失败日志（Java NoSuchBeanDefinitionException 的文案）', async () => {
    const logs = new MemoryLogs();
    const scheduler = newScheduler(logs);
    scheduler.trigger(definition(1, 'missing'));
    await until(() => logs.rows[0]?.status === 'FAILURE');
    expect(logs.rows[0]?.result).toBe("NoSuchBeanDefinitionException: No bean named 'missing' available");
  });

  it('创建日志失败时不执行处理器', async () => {
    const logs = new MemoryLogs();
    logs.failCreate = true;
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(handler.calls).toBe(0);
    expect(logs.rows).toHaveLength(0);
  });

  it('处理器执行中：Cron 到点与手动触发都等待，结束后按先后串行执行', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const gate = deferred();
    handler.gate = gate.promise;
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    await until(() => handler.calls === 1);
    scheduler.scheduleFirst(definition(2, 'h', { cronExpression: '0 0 0 1 1 ? 2099' }), Date.now() - 1);
    await new Promise((resolve) => setTimeout(resolve, 50)); // 等 Cron 的计时器先到
    scheduler.trigger(definition(3, 'h'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(handler.calls).toBe(1);
    expect(scheduler.knownIds()).toEqual([2n, 3n]);
    handler.gate = null;
    gate.resolve();
    await until(() => logs.rows.length === 3 && logs.rows[2]?.status === 'SUCCESS');
    expect(logs.rows.map((r) => r.jobId)).toEqual([1n, 2n, 3n]);
  });

  it('等待期间暂停、删除或重新调度：未开始的不执行，执行中的不受影响', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const gate = deferred();
    handler.gate = gate.promise;
    const scheduler = newScheduler(logs, handler);
    scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
    await until(() => handler.calls === 1);
    for (const id of [2, 3, 4]) {
      scheduler.scheduleFirst(definition(id, 'h'), Date.now() - 1);
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
    scheduler.unschedule(1n);
    scheduler.unschedule(2n);
    scheduler.remove(3n);
    scheduler.schedule(definition(4, 'h'));
    handler.gate = null;
    gate.resolve();
    await until(() => logs.rows[0]?.status === 'SUCCESS');
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(logs.rows.map((r) => r.jobId)).toEqual([1n]);
    expect(scheduler.scheduledIds()).toEqual([4n]);
  });

  it('落后 60 秒以内逐个补上，超过 60 秒合并为一次', async () => {
    const start = (behind: number): TestHandler => {
      const handler = new TestHandler('h');
      const first = Math.floor(Date.now() / 1000) * 1000 - behind;
      newScheduler(new MemoryLogs(), handler).scheduleFirst(definition(1, 'h', { cronExpression: '* * * * * ?' }), first);
      return handler;
    };
    const near = start(20_000);
    await until(() => near.calls >= 21);
    const far = start(70_000);
    await until(() => far.calls >= 1);
    await new Promise((resolve) => setTimeout(resolve, 300));
    // 合并后只剩正常到点的几次，不合并则有 71 次
    expect(far.calls).toBeLessThan(10);
  });

  it('集群忙锁：等锁释放后执行这一次；等待期间暂停则不再取锁', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const first = scripted('busy', 'busy', 'ok', 1, 1, 1);
    scheduler.enableCluster(first.redis, sameJob, () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
    await until(() => first.replies.length === 0);
    expect(handler.calls).toBe(1);
    expect(first.actions).toEqual(['claim', 'claim-overdue', 'claim-overdue', 'mark', 'renew', 'release']);

    const other = newScheduler(logs, handler);
    const second = scripted('busy', 'ok');
    other.enableCluster(second.redis, sameJob, () => Promise.resolve(0));
    other.scheduleFirst(definition(2, 'h'), Date.now() - 1);
    await until(() => second.replies.length === 1);
    other.unschedule(2n);
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(second.replies).toEqual(['ok']);
    expect(handler.calls).toBe(1);
  });

  it('集群等锁超过 60 秒：积压合并为一次，登记最近的计划时刻；已由其它实例执行的直接看最近的计划时刻', async () => {
    const seconds = (): number => Math.floor(Date.now() / 1000);
    const start = (...replies: (string | number)[]) => {
      const handler = new TestHandler('h');
      const scheduler = newScheduler(new MemoryLogs(), handler);
      const script = scripted(...replies);
      scheduler.enableCluster(script.redis, sameJob, () => Promise.resolve(0));
      const from = seconds() - 100;
      scheduler.scheduleFirst(definition(1, 'h', { cronExpression: '* * * * * ?' }), from * 1000);
      return { handler, script, from };
    };
    const winner = start('busy', 'ok', 1, 1, 1);
    await until(() => winner.script.replies.length === 0);
    expect(winner.handler.calls).toBe(1);
    // 等锁时一直认领原来的时刻，取得锁后才合并
    expect(winner.script.fires.slice(0, 2)).toEqual([String(winner.from), String(winner.from)]);
    expect(Number(winner.script.fires[2])).toBeGreaterThanOrEqual(winner.from + 98);

    const other = start('busy', 'duplicate', 'duplicate');
    await until(() => other.script.replies.length === 0);
    expect(other.script.actions.slice(0, 3)).toEqual(['claim', 'claim-overdue', 'claim-overdue']);
    expect(Number(other.script.fires[2])).toBeGreaterThanOrEqual(other.from + 98);
    expect(other.handler.calls).toBe(0);
  });

  it('认领或登记的应答丢失：重发后照常执行一次并释放', async () => {
    const lost = new Error('应答丢失');
    const run = async (...replies: (string | number | Error)[]): Promise<{ calls: number; actions: string[] }> => {
      const handler = new TestHandler('h');
      const scheduler = newScheduler(new MemoryLogs(), handler);
      const script = scripted(...replies);
      scheduler.enableCluster(script.redis, sameJob, () => Promise.resolve(0));
      scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
      await until(() => script.replies.length === 0);
      await new Promise((resolve) => setTimeout(resolve, 20));
      return { calls: handler.calls, actions: script.actions };
    };
    expect(await run(lost, lost, 'ok', 1, 1, 1)).toEqual({
      calls: 1,
      actions: ['claim', 'claim', 'claim', 'mark', 'renew', 'release'],
    });
    expect(await run('busy', lost, 'ok', lost, 1, 1, 1)).toEqual({
      calls: 1,
      actions: ['claim', 'claim-overdue', 'claim-overdue', 'mark', 'mark', 'renew', 'release'],
    });
    // 登记前已失去锁：不执行
    expect(await run('ok', 0, 0)).toEqual({ calls: 0, actions: ['claim', 'mark', 'release'] });
  });

  it('Redis 一直没有应答：超过认领窗口后放弃，不执行，最后尽力释放', async () => {
    const handler = new TestHandler('h');
    const scheduler = newScheduler(new MemoryLogs(), handler);
    const { redis, actions } = scripted(...Array.from({ length: 100 }, () => new Error('连接中断')));
    scheduler.enableCluster(redis, sameJob, () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h'), Date.now() - 1);
    await until(() => actions.includes('release'), 9_000);
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(actions.at(-1)).toBe('release');
    expect(actions.length).toBeLessThanOrEqual(30);
    expect(handler.calls).toBe(0);
  }, 15_000);

  it('集群暂停与恢复：只由处理恢复请求的实例补上，超出认领窗口也补；还没轮询到暂停的实例同样能补', async () => {
    const start = (...replies: (string | number)[]) => {
      const handler = new TestHandler('h');
      const scheduler = newScheduler(new MemoryLogs(), handler);
      const script = scripted(...replies);
      scheduler.enableCluster(script.redis, sameJob, () => Promise.resolve(0));
      return { handler, scheduler, script };
    };
    const job = definition(1, 'h');
    for (const takeover of [false, true]) {
      const { handler, scheduler, script } = start('ok', 1, 1, 1);
      scheduler.scheduleFirst(job, Date.now() + 100);
      scheduler.pause(job);
      await new Promise((resolve) => setTimeout(resolve, 200));
      scheduler.schedule(job, takeover);
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(handler.calls).toBe(takeover ? 1 : 0);
      expect(script.actions).toEqual(takeover ? ['claim-overdue', 'mark', 'renew', 'release'] : []);
    }
    // 等锁期间其它实例暂停，本实例还没轮询到就处理了恢复请求
    const unaware = start('busy', 'ok', 1, 1, 1);
    unaware.scheduler.scheduleFirst(job, Date.now() - 1);
    await until(() => unaware.script.replies.length === 4);
    unaware.scheduler.schedule(job, true);
    await until(() => unaware.script.replies.length === 0);
    expect(unaware.handler.calls).toBe(1);
  });

  it('认领后才发现已在其它实例暂停：不登记，保留这一次，恢复后执行一次', async () => {
    const handler = new TestHandler('h');
    const scheduler = newScheduler(new MemoryLogs(), handler);
    const { redis, replies, actions } = scripted('ok', 1, 'ok', 1, 1, 1);
    let paused = true;
    scheduler.enableCluster(redis, (job) => Promise.resolve(paused ? null : job), () => Promise.resolve(0));
    const job = definition(1, 'h');
    scheduler.scheduleFirst(job, Date.now() - 1);
    await until(() => replies.length === 4);
    expect(actions).toEqual(['claim', 'release']);
    expect(handler.calls).toBe(0);
    expect(scheduler.matches(job)).toBe(false); // 轮询会按库重新对齐
    paused = false;
    scheduler.schedule(job, true);
    await until(() => replies.length === 0);
    expect(handler.calls).toBe(1);
  });

  it('按 Cron 触发，暂停后不再触发', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    expect(scheduler.schedule(definition(1, 'h', { cronExpression: '* * * * * ?' }))).toBe(true);
    expect(scheduler.scheduledIds()).toEqual([1n]);
    await until(() => handler.calls >= 1, 2500);
    scheduler.unschedule(1n);
    const calls = handler.calls;
    await new Promise((resolve) => setTimeout(resolve, 1200));
    expect(handler.calls).toBe(calls);
    expect(scheduler.scheduledIds()).toEqual([]);
  });

  it('表达式不正确或没有下一次触发时不调度', () => {
    const scheduler = newScheduler(new MemoryLogs(), new TestHandler('h'));
    expect(scheduler.schedule(definition(1, 'h', { cronExpression: 'bad' }))).toBe(false);
    expect(scheduler.schedule(definition(2, 'h', { cronExpression: '0 0 0 1 1 ? 2020' }))).toBe(false);
    expect(scheduler.scheduledIds()).toEqual([]);
  });

  it('最后一次触发之后移出调度', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    // 已过的第一次触发立即执行，之后 2020 年不再触发
    expect(scheduler.scheduleFirst(definition(1, 'h', { cronExpression: '0 0 0 1 1 ? 2020' }), Date.now() - 1)).toBe(true);
    await until(() => handler.calls === 1 && scheduler.scheduledIds().length === 0);
  });

  it('remove 取消排队中的手动触发', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const gate = deferred();
    handler.gate = gate.promise;
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    await until(() => handler.calls === 1);
    scheduler.trigger(definition(2, 'h'));
    expect(scheduler.knownIds()).toEqual([2n]);
    scheduler.remove(2n);
    expect(scheduler.knownIds()).toEqual([]);
    handler.gate = null;
    gate.resolve();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(handler.calls).toBe(1);
    expect(logs.rows.map((r) => r.jobId)).toEqual([1n]);
  });

  it('stop 到期后中止处理器的 signal，结果照常写入', async () => {
    const logs = new MemoryLogs();
    const handler: JobHandler = {
      name: 'slow',
      execute: (_param, signal) =>
        new Promise((_, reject) => {
          signal.addEventListener('abort', () => reject(new Error('已中止')), { once: true });
        }),
    };
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'slow'));
    await until(() => logs.rows.length === 1);
    expect(await scheduler.stop(50)).toBe(false);
    expect(logs.rows[0]).toMatchObject({ status: 'FAILURE', result: '已中止' });
  });

  it('手动触发后立即停机，尚未开始和排队中的任务都不写执行日志', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h', []);
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    scheduler.trigger(definition(2, 'h'));
    scheduler.standby();
    scheduler.trigger(definition(3, 'h'));
    expect(await scheduler.stop(1000)).toBe(true);
    expect(handler.calls).toBe(0);
    expect(logs.rows).toEqual([]);
  });

  it('standby 结束重试等待与排队，不再开始新的尝试', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h', [new Error('失败')]);
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    scheduler.scheduleFirst(definition(2, 'h', { retryCount: 5, retryInterval: 60_000 }), Date.now() + 30);
    await until(() => handler.calls === 2);
    const begin = Date.now();
    expect(await scheduler.stop(1000)).toBe(true);
    expect(Date.now() - begin).toBeLessThan(500);
    expect(handler.calls).toBe(2);
    expect(scheduler.schedule(definition(3, 'h', { cronExpression: '* * * * * ?' }))).toBe(false);
    scheduler.trigger(definition(4, 'h'));
    expect(scheduler.knownIds()).toEqual([]);
  });
});
