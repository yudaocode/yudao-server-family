import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { jobLogResp, type JobLogRespVO, jobResp, type JobRespVO, JobSaveReqVO } from './job.dto.js';
import { JobService } from './job.service.js';
import { JobLogService } from './job-log.service.js';

/** get_next_times 的 count 缺省值（JobController#getJobNextTimes 的 defaultValue）。 */
const DEFAULT_NEXT_TIMES = 5;

@Controller()
export class JobController {
  constructor(@Inject(JobService) private readonly jobs: JobService) {}

  @Route('POST', '/infra/job/create', requirePermission('infra:job:create'))
  async createJob(@Ctx() ctx: WebContext, @JsonBody(JobSaveReqVO) req: JobSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.jobs.createJob(ctx.client().operator, req));
  }

  @Route('PUT', '/infra/job/update', requirePermission('infra:job:update'))
  async updateJob(@Ctx() ctx: WebContext, @JsonBody(JobSaveReqVO) req: JobSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.jobs.updateJob(ctx.client().operator, req);
    return success(true);
  }

  @Route('PUT', '/infra/job/update-status', requirePermission('infra:job:update'))
  async updateJobStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const status = ctx.requiredInt('status');
    await ctx.authorize();
    await this.jobs.updateJobStatus(ctx.client().operator, id, status);
    return success(true);
  }

  @Route('DELETE', '/infra/job/delete', requirePermission('infra:job:delete'))
  async deleteJob(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.jobs.deleteJob(ctx.client().operator, id);
    return success(true);
  }

  @Route('DELETE', '/infra/job/delete-list', requirePermission('infra:job:delete'))
  async deleteJobList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.jobs.deleteJobList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  @Route('PUT', '/infra/job/trigger', requirePermission('infra:job:trigger'))
  async triggerJob(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.jobs.triggerJob(id);
    return success(true);
  }

  @Route('POST', '/infra/job/sync', requirePermission('infra:job:create'))
  async syncJob(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.jobs.syncJob();
    return success(true);
  }

  @Route('GET', '/infra/job/get', requirePermission('infra:job:query'))
  async getJob(@Ctx() ctx: WebContext): Promise<CommonResult<JobRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.jobs.getJob(id);
    return success(row === null ? null : jobResp(row));
  }

  @Route('GET', '/infra/job/page', requirePermission('infra:job:query'))
  async getJobPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<JobRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const status = query.int('status');
    const handlerName = query.string('handlerName');
    query.done();
    await ctx.authorize();
    const result = await this.jobs.getJobPage({ page, name, status, handlerName });
    return success({ list: result.list.map(jobResp), total: result.total });
  }

  @Route('GET', '/infra/job/get_next_times', requirePermission('infra:job:query'))
  async getJobNextTimes(@Ctx() ctx: WebContext): Promise<CommonResult<Date[]>> {
    const id = ctx.requiredLong('id');
    const count = ctx.defaultInt('count', DEFAULT_NEXT_TIMES);
    await ctx.authorize();
    return success(await this.jobs.getJobNextTimes(id, count));
  }
}

@Controller()
export class JobLogController {
  constructor(@Inject(JobLogService) private readonly logs: JobLogService) {}

  @Route('GET', '/infra/job-log/get', requirePermission('infra:job:query'))
  async getJobLog(@Ctx() ctx: WebContext): Promise<CommonResult<JobLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.logs.getJobLog(id);
    return success(row === null ? null : jobLogResp(row));
  }

  @Route('GET', '/infra/job-log/page', requirePermission('infra:job:query'))
  async getJobLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<JobLogRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const jobId = query.long('jobId');
    const handlerName = query.string('handlerName');
    const beginTime = query.time('beginTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const endTime = query.time('endTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const status = query.int('status');
    query.done();
    await ctx.authorize();
    const result = await this.logs.getJobLogPage({ page, jobId, handlerName, beginTime, endTime, status });
    return success({ list: result.list.map(jobLogResp), total: result.total });
  }
}
