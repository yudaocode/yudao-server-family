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
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { apiAccessLogResp, type ApiAccessLogRespVO } from './api-log.dto.js';
import { exportApiAccessLogExcel } from './api-log.excel.js';
import type { ApiAccessLogPageQuery } from './api-log.repository.js';
import { ApiLogService } from './api-log.service.js';

/** ApiAccessLogController：管理后台 - API 访问日志。 */
@Controller()
export class ApiAccessLogController {
  constructor(
    @Inject(ApiLogService) private readonly logs: ApiLogService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/api-access-log/get', requirePermission('infra:api-access-log:query'))
  async getApiAccessLog(@Ctx() ctx: WebContext): Promise<CommonResult<ApiAccessLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const scope = await ctx.tenantScope();
    const row = await this.logs.getAccessLog(scope, id);
    return success(row === null ? null : apiAccessLogResp(row));
  }

  /** ApiAccessLogPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'applicationName', type: 'string', required: false })
  @ApiQuery({ name: 'requestUrl', type: 'string', required: false })
  @ApiQuery({ name: 'beginTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'duration', type: 'integer', required: false })
  @ApiQuery({ name: 'resultCode', type: 'integer', required: false })
  @Route('GET', '/infra/api-access-log/page', requirePermission('infra:api-access-log:query'))
  async getApiAccessLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ApiAccessLogRespVO>>> {
    const query = this.accessLogPageQuery(ctx);
    const scope = await ctx.tenantScope();
    const result = await this.logs.getAccessLogPage(scope, query);
    return success({ list: result.list.map(apiAccessLogResp), total: result.total });
  }

  /** ApiAccessLogController#exportApiAccessLogExcel（@Valid ApiAccessLogPageReqVO，权限 infra:api-access-log:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'applicationName', type: 'string', required: false })
  @ApiQuery({ name: 'requestUrl', type: 'string', required: false })
  @ApiQuery({ name: 'beginTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'duration', type: 'integer', required: false })
  @ApiQuery({ name: 'resultCode', type: 'integer', required: false })
  @Route('GET', '/infra/api-access-log/export-excel', requirePermission('infra:api-access-log:export'))
  async exportApiAccessLogExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.accessLogPageQuery(ctx);
    const scope = await ctx.tenantScope();
    sendExcel(response, await exportApiAccessLogExcel(this.logs, scope, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private accessLogPageQuery(ctx: WebContext): ApiAccessLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const applicationName = query.string('applicationName');
    const requestUrl = query.string('requestUrl');
    const beginTime = query.timeRange('beginTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    const duration = query.int('duration');
    const resultCode = query.int('resultCode');
    query.done();
    return { page, userId, userType, applicationName, requestUrl, beginTime, duration, resultCode };
  }
}
