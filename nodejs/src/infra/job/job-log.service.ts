/**
 * 定时任务执行日志（JobLogServiceImpl，同时是调度器的 JobLogFrameworkService）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { JobLogWriter } from '../../framework/job/scheduler.js';
import { JobLogStatus } from '../enums/index.js';
import { type JobLog, type JobLogPageQuery, JobLogRepository } from './job.repository.js';

@Injectable()
export class JobLogService implements JobLogWriter {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(JobLogRepository) private readonly repository: JobLogRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** JobLogServiceImpl#createJobLog：写一条 RUNNING 日志。调度没有登录用户，creator、updater 取列默认值；result 不写（列默认空串）。 */
  createJobLog(
    jobId: bigint,
    beginTime: Date,
    handlerName: string,
    handlerParam: string | null,
    executeIndex: number,
  ): Promise<bigint> {
    const values: Record<string, unknown> = {
      job_id: jobId,
      handler_name: handlerName,
      execute_index: executeIndex,
      begin_time: this.clock.format(beginTime),
      status: JobLogStatus.RUNNING,
      ...insertAudit(this.clock.format(new Date()), null),
    };
    setIfNotNull(values, 'handler_param', handlerParam);
    return this.repository.insert(this.manager, values);
  }

  /**
   * JobLogServiceImpl#updateJobLogResultAsync：写结束时间、时长、状态与结果；result 为 null 时不写（updateById 跳过 null）。
   * 结果超出列宽时按 MySQL strict 写库失败，日志停在 RUNNING（与 Java 一样只记错误）。
   */
  async updateJobLogResult(
    logId: bigint,
    endTime: Date,
    duration: number,
    success: boolean,
    result: string | null,
  ): Promise<void> {
    const values: Record<string, unknown> = {
      end_time: this.clock.format(endTime),
      duration,
      status: success ? JobLogStatus.SUCCESS : JobLogStatus.FAILURE,
      ...updateAudit(this.clock.format(new Date()), null),
    };
    setIfNotNull(values, 'result', result);
    await this.repository.updateById(this.manager, logId, values);
  }

  /** JobLogServiceImpl#cleanJobLog。 */
  cleanJobLog(exceedDay: number, deleteLimit: number): Promise<number> {
    return this.repository.clean(this.manager, this.clock, exceedDay, deleteLimit);
  }

  /** JobLogServiceImpl#getJobLog。 */
  getJobLog(id: bigint): Promise<JobLog | null> {
    return this.repository.selectById(this.manager, this.clock, id);
  }

  /** JobLogServiceImpl#getJobLogPage。 */
  getJobLogPage(req: JobLogPageQuery): Promise<PageResult<JobLog>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }
}
