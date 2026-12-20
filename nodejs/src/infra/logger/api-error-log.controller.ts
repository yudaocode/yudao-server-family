import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { apiErrorLogResp, type ApiErrorLogRespVO } from './api-log.dto.js';
import { ApiLogService } from './api-log.service.js';

/** ApiErrorLogController：管理后台 - API 错误日志。导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class ApiErrorLogController {
  constructor(@Inject(ApiLogService) private readonly logs: ApiLogService) {}

  /** 标记处理状态：id、processStatus 都是必填的查询参数，状态值不校验。 */
  @Route('PUT', '/infra/api-error-log/update-status', requirePermission('infra:api-error-log:update-status'))
  async updateApiErrorLogProcess(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const processStatus = ctx.requiredInt('processStatus');
    const scope = await ctx.tenantScope();
    await this.logs.updateErrorLogProcess(scope, id, processStatus, ctx.client().operator);
    return success(true);
  }

  @Route('GET', '/infra/api-error-log/get', requirePermission('infra:api-error-log:query'))
  async getApiErrorLog(@Ctx() ctx: WebContext): Promise<CommonResult<ApiErrorLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const scope = await ctx.tenantScope();
    const row = await this.logs.getErrorLog(scope, id);
    return success(row === null ? null : apiErrorLogResp(row));
  }

  /** ApiErrorLogPageReqVO（@Valid）。 */
  @Route('GET', '/infra/api-error-log/page', requirePermission('infra:api-error-log:query'))
  async getApiErrorLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ApiErrorLogRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const applicationName = query.string('applicationName');
    const requestUrl = query.string('requestUrl');
    const exceptionTime = query.timeRange('exceptionTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const processStatus = query.int('processStatus');
    query.done();
    const scope = await ctx.tenantScope();
    const result = await this.logs.getErrorLogPage(scope, {
      page,
      userId,
      userType,
      applicationName,
      requestUrl,
      exceptionTime,
      processStatus,
    });
    return success({ list: result.list.map(apiErrorLogResp), total: result.total });
  }
}
