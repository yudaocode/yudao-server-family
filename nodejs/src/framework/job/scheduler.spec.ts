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
    const replies = ['outside', 'ok', 0, 0];
    const redis = { eval: () => Promise.resolve(replies.shift()) } as unknown as RedisClient;
    scheduler.enableCluster(redis, () => Promise.resolve(true), () => Promise.resolve(0));
    scheduler.scheduleFirst(definition(1, 'h', { retryCount: 3 }), Date.now() - 1);
    await until(() => replies.length === 0);
    expect(handler.calls).toBe(0);
    expect(logs.rows.map((row) => row.status)).toEqual(['FAILURE']);
  });

  it('手动触发排队后重新核对任务，已删除的任务不执行', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const scheduler = newScheduler(logs, handler);
    const replies = ['busy', 'ok', 1];
    const redis = { eval: () => Promise.resolve(replies.shift()) } as unknown as RedisClient;
    scheduler.enableCluster(redis, () => Promise.resolve(false), () => Promise.resolve(0));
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

  it('处理器执行中：Cron 到点跳过，手动触发排队、随后串行执行', async () => {
    const logs = new MemoryLogs();
    const handler = new TestHandler('h');
    const gate = deferred();
    handler.gate = gate.promise;
    const scheduler = newScheduler(logs, handler);
    scheduler.trigger(definition(1, 'h'));
    await until(() => handler.calls === 1);
    scheduler.scheduleFirst(definition(2, 'h', { cronExpression: '0 0 0 1 1 ? 2099' }), Date.now() - 1);
    scheduler.trigger(definition(3, 'h'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(handler.calls).toBe(1); // Cron 到点被跳过，手动触发在排队
    expect(scheduler.knownIds()).toEqual([2n, 3n]);
    handler.gate = null;
    gate.resolve();
    await until(() => handler.calls === 2 && logs.rows.length === 2 && logs.rows[1]?.status === 'SUCCESS');
    expect(logs.rows.map((r) => r.jobId)).toEqual([1n, 3n]);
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
