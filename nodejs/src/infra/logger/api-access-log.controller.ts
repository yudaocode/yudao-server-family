import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { apiAccessLogResp, type ApiAccessLogRespVO } from './api-log.dto.js';
import { ApiLogService } from './api-log.service.js';

/** ApiAccessLogController：管理后台 - API 访问日志。导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class ApiAccessLogController {
  constructor(@Inject(ApiLogService) private readonly logs: ApiLogService) {}

  @Route('GET', '/infra/api-access-log/get', requirePermission('infra:api-access-log:query'))
  async getApiAccessLog(@Ctx() ctx: WebContext): Promise<CommonResult<ApiAccessLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const scope = await ctx.tenantScope();
    const row = await this.logs.getAccessLog(scope, id);
    return success(row === null ? null : apiAccessLogResp(row));
  }

  /** ApiAccessLogPageReqVO（@Valid）。 */
  @Route('GET', '/infra/api-access-log/page', requirePermission('infra:api-access-log:query'))
  async getApiAccessLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ApiAccessLogRespVO>>> {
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
    const scope = await ctx.tenantScope();
    const result = await this.logs.getAccessLogPage(scope, {
      page,
      userId,
      userType,
      applicationName,
      requestUrl,
      beginTime,
      duration,
      resultCode,
    });
    return success({ list: result.list.map(apiAccessLogResp), total: result.total });
  }
}
