import type { DataSource } from 'typeorm';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { type JobHandler, type JobLogWriter, JobScheduler } from '../../framework/job/scheduler.js';
import { JobStatus } from '../enums/index.js';
import type { Job, JobRepository } from './job.repository.js';
import { JobService } from './job.service.js';

/**
 * 暂停、恢复、删除与执行的先后，对照 Quartz 2.5.2：到点时上次没执行完或任务已暂停，这一次推迟到执行结束、恢复之后。
 * Cron 近期只有一个计划时刻（下一个在 2099 年），不论落后多久 Java 都恰好补一次。
 */
describe('暂停与恢复任务', () => {
  const HANDLER = 'h';
  const pause = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));
  const poll = <T>(read: () => T) => expect.poll(read, { timeout: 3_000 });

  let at: number;
  let row: Job | null;
  let logs: { executeIndex: number; success: boolean | null }[];
  let gate: Promise<void> | null;
  let release: () => void;
  let scheduler: JobScheduler;
  let service: JobService;

  beforeEach(async () => {
    at = Math.floor(Date.now() / 1000) * 1000 + 3_000;
    const wall = new Date(at + 8 * 3_600_000); // Asia/Shanghai
    row = {
      id: 1n,
      name: '测试任务',
      status: JobStatus.NORMAL,
      handlerName: HANDLER,
      handlerParam: null,
      cronExpression: `${wall.getUTCSeconds()} ${wall.getUTCMinutes()} ${wall.getUTCHours()} ${wall.getUTCDate()} ${wall.getUTCMonth() + 1} ? ${wall.getUTCFullYear()},2099`,
      retryCount: 0,
      retryInterval: 0,
      monitorTimeout: 0,
      createTime: new Date(),
    };
    logs = [];
    gate = null;
    const writer: JobLogWriter = {
      createJobLog: (_id, _begin, _name, _param, executeIndex) => Promise.resolve(BigInt(logs.push({ executeIndex, success: null }))),
      updateJobLogResult: (id, _end, _duration, success) => {
        logs[Number(id) - 1]!.success = success;
        return Promise.resolve();
      },
    };
    const handler: JobHandler = {
      name: HANDLER,
      execute: async () => {
        await gate;
        return null;
      },
    };
    const repository = {
      selectList: () => Promise.resolve(row ? [row] : []),
      selectById: () => Promise.resolve(row),
      updateById: (_manager: unknown, _id: bigint, values: Partial<Job>) => {
        row = { ...row!, ...values };
        return Promise.resolve(1);
      },
      deleteByIds: () => {
        row = null;
        return Promise.resolve(1);
      },
    } as unknown as JobRepository;
    scheduler = new JobScheduler(writer, 'Asia/Shanghai', [handler]);
    service = new JobService({ manager: {} } as unknown as DataSource, repository, new ZoneClock('Asia/Shanghai'), scheduler);
    await service.start();
  });

  afterEach(() => scheduler.stop(1_000));

  const setStatus = (status: number): Promise<void> => service.updateJobStatus(1n, 1n, status);
  const passed = (): Promise<void> => pause(at - Date.now() + 200);

  /** 手动触发并停在处理器里，直到 release。 */
  async function occupy(): Promise<void> {
    gate = new Promise((resolve) => {
      release = resolve;
    });
    await service.triggerJob(1n);
    await poll(() => logs.length).toBe(1);
  }

  it('空闲时暂停，过点后恢复：恢复前不执行，恢复后恰好一次', async () => {
    await setStatus(JobStatus.STOP);
    await passed();
    expect(logs).toEqual([]);
    await setStatus(JobStatus.NORMAL);
    await poll(() => logs).toEqual([{ executeIndex: 1, success: true }]);
    await pause(300);
    expect(logs).toHaveLength(1);
  });

  it('忙时到点，放行前暂停：执行中的跑完，恢复后恰好补一次', async () => {
    await occupy();
    await passed();
    await setStatus(JobStatus.STOP);
    release();
    await poll(() => logs[0]?.success).toBe(true);
    await pause(300);
    expect(logs).toHaveLength(1);
    await setStatus(JobStatus.NORMAL);
    await poll(() => logs.map((log) => log.success)).toEqual([true, true]);
    await pause(300);
    expect(logs).toHaveLength(2);
  });

  it('忙时到点，放行前删除：执行中的跑完，不再新增', async () => {
    await occupy();
    await passed();
    await service.deleteJob(1n, 1n);
    release();
    await poll(() => logs[0]?.success).toBe(true);
    await pause(300);
    expect(logs).toHaveLength(1);
  });

  it('暂停时手动执行一次，不影响恢复后的补跑', async () => {
    await setStatus(JobStatus.STOP);
    await service.triggerJob(1n);
    await poll(() => logs).toEqual([{ executeIndex: 1, success: true }]);
    await passed();
    expect(logs).toHaveLength(1);
    await setStatus(JobStatus.NORMAL);
    await poll(() => logs.length).toBe(2);
  });

  it('暂停期间「同步」：Java 重建触发器，恢复后不补同步之前错过的', async () => {
    await setStatus(JobStatus.STOP);
    await passed();
    await service.syncJob();
    await setStatus(JobStatus.NORMAL);
    await pause(300);
    expect(logs).toEqual([]);
  });
});
