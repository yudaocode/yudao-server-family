import type { DataSource } from 'typeorm';
import { describe, expect, it, vi } from 'vitest';

import { ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { JobScheduler } from '../../framework/job/scheduler.js';
import type { JobSaveReqVO } from './job.dto.js';
import type { Job, JobFilter, JobRepository } from './job.repository.js';
import { JobService } from './job.service.js';

describe('创建任务查重（JobMapper#selectByHandlerName 是 selectOne）', () => {
  /** 库里已有 existing 个同名任务时创建，返回抛出的错误。 */
  async function create(existing: number): Promise<unknown> {
    const insert = vi.fn();
    const repository = {
      selectList: (_manager: unknown, _clock: unknown, _filter: JobFilter, limit = existing) =>
        Promise.resolve(Array.from({ length: Math.min(existing, limit) }, (_, index) => ({ id: BigInt(index + 1) }) as Job)),
      insert,
    } as unknown as JobRepository;
    const scheduler = new JobScheduler({} as never, 'Asia/Shanghai', [{ name: 'h', execute: () => Promise.resolve(null) }]);
    const service = new JobService({ manager: {} } as unknown as DataSource, repository, new ZoneClock('Asia/Shanghai'), scheduler);
    const request = { id: null, name: '任务', handlerName: 'h', cronExpression: '0 0 1 * * ?' } as unknown as JobSaveReqVO;
    const error: unknown = await service.createJob(1n, request).then(
      () => null,
      (reason: unknown) => reason,
    );
    expect(insert).not.toHaveBeenCalled();
    return error;
  }

  it('已有一行报处理器已存在，已有多行按系统异常', async () => {
    const one = await create(1);
    expect(one).toBeInstanceOf(ServiceException);
    expect(one).toMatchObject({ code: 1_001_001_001 });
    expect(await create(2)).toBeInstanceOf(SystemError);
  });

  it('查询后续执行时间不额外限制 count（对齐 Java CronUtils）', async () => {
    const job = {
      id: 1n,
      name: '每秒任务',
      status: 1,
      handlerName: 'h',
      handlerParam: null,
      cronExpression: '0/1 * * * * ?',
      retryCount: 0,
      retryInterval: 0,
      monitorTimeout: 0,
      createTime: new Date(),
    } as Job;
    const repository = {
      selectById: () => Promise.resolve(job),
    } as unknown as JobRepository;
    const scheduler = new JobScheduler({} as never, 'Asia/Shanghai', [{ name: 'h', execute: () => Promise.resolve(null) }]);
    const service = new JobService({ manager: {} } as unknown as DataSource, repository, new ZoneClock('Asia/Shanghai'), scheduler);

    await expect(service.getJobNextTimes(1n, 10_001)).resolves.toHaveLength(10_001);
  });
});
