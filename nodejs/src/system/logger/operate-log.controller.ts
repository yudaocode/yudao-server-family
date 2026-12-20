import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { type OperateLogRespVO, OperateLogService } from './operate-log.service.js';

/** 导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class OperateLogController {
  constructor(@Inject(OperateLogService) private readonly logs: OperateLogService) {}

  @Route('GET', '/system/operate-log/get', requirePermission('system:operate-log:query'))
  async getOperateLog(@Ctx() ctx: WebContext): Promise<CommonResult<OperateLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    return success(await this.logs.getOperateLog(ts, id));
  }

  /** OperateLogPageReqVO（@Valid）。 */
  @Route('GET', '/system/operate-log/page', requirePermission('system:operate-log:query'))
  async pageOperateLog(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<OperateLogRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const bizId = query.long('bizId');
    const type = query.string('type');
    const subType = query.string('subType');
    const action = query.string('action');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    return success(await this.logs.getOperateLogPage(ts, { page, userId, bizId, type, subType, action, createTime }));
  }
}
