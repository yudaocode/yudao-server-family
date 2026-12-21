import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { jobLogResp, type JobLogRespVO, jobResp, type JobRespVO, JobSaveReqVO } from './job.dto.js';
import { exportJobExcel, exportJobLogExcel } from './job.excel.js';
import type { JobLogPageQuery, JobPageQuery } from './job.repository.js';
import { JobService } from './job.service.js';
import { JobLogService } from './job-log.service.js';

/** get_next_times 的 count 缺省值（JobController#getJobNextTimes 的 defaultValue）。 */
const DEFAULT_NEXT_TIMES = 5;

@Controller()
export class JobController {
  constructor(
    @Inject(JobService) private readonly jobs: JobService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: JobSaveReqVO })
  @Route('POST', '/infra/job/create', requirePermission('infra:job:create'))
  async createJob(@Ctx() ctx: WebContext, @JsonBody(JobSaveReqVO) req: JobSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.jobs.createJob(ctx.client().operator, req));
  }

  @ApiBody({ type: JobSaveReqVO })
  @Route('PUT', '/infra/job/update', requirePermission('infra:job:update'))
  async updateJob(@Ctx() ctx: WebContext, @JsonBody(JobSaveReqVO) req: JobSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.jobs.updateJob(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @ApiQuery({ name: 'status', type: 'integer' })
  @Route('PUT', '/infra/job/update-status', requirePermission('infra:job:update'))
  async updateJobStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const status = ctx.requiredInt('status');
    await ctx.authorize();
    await this.jobs.updateJobStatus(ctx.client().operator, id, status);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/job/delete', requirePermission('infra:job:delete'))
  async deleteJob(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.jobs.deleteJob(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/job/delete-list', requirePermission('infra:job:delete'))
  async deleteJobList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.jobs.deleteJobList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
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

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/job/get', requirePermission('infra:job:query'))
  async getJob(@Ctx() ctx: WebContext): Promise<CommonResult<JobRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.jobs.getJob(id);
    return success(row === null ? null : jobResp(row));
  }

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'handlerName', type: 'string', required: false })
  @Route('GET', '/infra/job/page', requirePermission('infra:job:query'))
  async getJobPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<JobRespVO>>> {
    const query = this.jobPageQuery(ctx);
    await ctx.authorize();
    const result = await this.jobs.getJobPage(query);
    return success({ list: result.list.map(jobResp), total: result.total });
  }

  /** JobController#exportJobExcel（@Valid JobPageReqVO，权限 infra:job:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'handlerName', type: 'string', required: false })
  @Route('GET', '/infra/job/export-excel', requirePermission('infra:job:export'))
  async exportJobExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.jobPageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportJobExcel(this.jobs, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private jobPageQuery(ctx: WebContext): JobPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const status = query.int('status');
    const handlerName = query.string('handlerName');
    query.done();
    return { page, name, status, handlerName };
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @ApiQuery({ name: 'count', type: 'integer', required: false })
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
  constructor(
    @Inject(JobLogService) private readonly logs: JobLogService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/job-log/get', requirePermission('infra:job:query'))
  async getJobLog(@Ctx() ctx: WebContext): Promise<CommonResult<JobLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.logs.getJobLog(id);
    return success(row === null ? null : jobLogResp(row));
  }

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'jobId', type: 'integer', required: false })
  @ApiQuery({ name: 'handlerName', type: 'string', required: false })
  @ApiQuery({ name: 'beginTime', type: 'string', required: false })
  @ApiQuery({ name: 'endTime', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/infra/job-log/page', requirePermission('infra:job:query'))
  async getJobLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<JobLogRespVO>>> {
    const query = this.jobLogPageQuery(ctx);
    await ctx.authorize();
    const result = await this.logs.getJobLogPage(query);
    return success({ list: result.list.map(jobLogResp), total: result.total });
  }

  /** JobLogController#exportJobLogExcel（@Valid JobLogPageReqVO，权限 infra:job:export，Java 如此）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'jobId', type: 'integer', required: false })
  @ApiQuery({ name: 'handlerName', type: 'string', required: false })
  @ApiQuery({ name: 'beginTime', type: 'string', required: false })
  @ApiQuery({ name: 'endTime', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/infra/job-log/export-excel', requirePermission('infra:job:export'))
  async exportJobLogExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.jobLogPageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportJobLogExcel(this.logs, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private jobLogPageQuery(ctx: WebContext): JobLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const jobId = query.long('jobId');
    const handlerName = query.string('handlerName');
    const beginTime = query.time('beginTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const endTime = query.time('endTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const status = query.int('status');
    query.done();
    return { page, jobId, handlerName, beginTime, endTime, status };
  }
}
