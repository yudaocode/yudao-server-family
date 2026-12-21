import { ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { apiErrorLogResp, type ApiErrorLogRespVO } from './api-log.dto.js';
import { exportApiErrorLogExcel } from './api-log.excel.js';
import type { ApiErrorLogPageQuery } from './api-log.repository.js';
import { ApiLogService } from './api-log.service.js';

/** ApiErrorLogController：管理后台 - API 错误日志。 */
@Controller()
export class ApiErrorLogController {
  constructor(
    @Inject(ApiLogService) private readonly logs: ApiLogService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  /** 标记处理状态：id、processStatus 都是必填的查询参数，状态值不校验。 */
  @ApiQuery({ name: 'id', type: 'integer' })
  @ApiQuery({ name: 'processStatus', type: 'integer' })
  @Route('PUT', '/infra/api-error-log/update-status', requirePermission('infra:api-error-log:update-status'))
  async updateApiErrorLogProcess(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const processStatus = ctx.requiredInt('processStatus');
    const scope = await ctx.tenantScope();
    await this.logs.updateErrorLogProcess(scope, id, processStatus, ctx.client().operator);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/api-error-log/get', requirePermission('infra:api-error-log:query'))
  async getApiErrorLog(@Ctx() ctx: WebContext): Promise<CommonResult<ApiErrorLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const scope = await ctx.tenantScope();
    const row = await this.logs.getErrorLog(scope, id);
    return success(row === null ? null : apiErrorLogResp(row));
  }

  /** ApiErrorLogPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'applicationName', type: 'string', required: false })
  @ApiQuery({ name: 'requestUrl', type: 'string', required: false })
  @ApiQuery({ name: 'exceptionTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'processStatus', type: 'integer', required: false })
  @Route('GET', '/infra/api-error-log/page', requirePermission('infra:api-error-log:query'))
  async getApiErrorLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ApiErrorLogRespVO>>> {
    const query = this.errorLogPageQuery(ctx);
    const scope = await ctx.tenantScope();
    const result = await this.logs.getErrorLogPage(scope, query);
    return success({ list: result.list.map(apiErrorLogResp), total: result.total });
  }

  /** ApiErrorLogController#exportApiErrorLogExcel（@Valid ApiErrorLogPageReqVO，权限 infra:api-error-log:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'applicationName', type: 'string', required: false })
  @ApiQuery({ name: 'requestUrl', type: 'string', required: false })
  @ApiQuery({ name: 'exceptionTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'processStatus', type: 'integer', required: false })
  @Route('GET', '/infra/api-error-log/export-excel', requirePermission('infra:api-error-log:export'))
  async exportApiErrorLogExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.errorLogPageQuery(ctx);
    const scope = await ctx.tenantScope();
    sendExcel(response, await exportApiErrorLogExcel(this.logs, scope, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private errorLogPageQuery(ctx: WebContext): ApiErrorLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const applicationName = query.string('applicationName');
    const requestUrl = query.string('requestUrl');
    const exceptionTime = query.timeRange('exceptionTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const processStatus = query.int('processStatus');
    query.done();
    return { page, userId, userType, applicationName, requestUrl, exceptionTime, processStatus };
  }
}
