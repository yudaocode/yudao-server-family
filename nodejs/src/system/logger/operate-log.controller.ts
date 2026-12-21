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
import { exportOperateLogExcel } from './operate-log.excel.js';
import { type OperateLogPageQuery, type OperateLogRespVO, OperateLogService } from './operate-log.service.js';

@Controller()
export class OperateLogController {
  constructor(
    @Inject(OperateLogService) private readonly logs: OperateLogService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/operate-log/get', requirePermission('system:operate-log:query'))
  async getOperateLog(@Ctx() ctx: WebContext): Promise<CommonResult<OperateLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    return success(await this.logs.getOperateLog(ts, id));
  }

  /** OperateLogPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'bizId', type: 'integer', required: false })
  @ApiQuery({ name: 'type', type: 'string', required: false })
  @ApiQuery({ name: 'subType', type: 'string', required: false })
  @ApiQuery({ name: 'action', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/operate-log/page', requirePermission('system:operate-log:query'))
  async pageOperateLog(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<OperateLogRespVO>>> {
    const query = this.operateLogPageQuery(ctx);
    const ts = await ctx.tenantScope();
    return success(await this.logs.getOperateLogPage(ts, query));
  }

  /** OperateLogController#exportOperateLog（@Valid OperateLogPageReqVO，权限 system:operate-log:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'bizId', type: 'integer', required: false })
  @ApiQuery({ name: 'type', type: 'string', required: false })
  @ApiQuery({ name: 'subType', type: 'string', required: false })
  @ApiQuery({ name: 'action', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/operate-log/export-excel', requirePermission('system:operate-log:export'))
  async exportOperateLog(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.operateLogPageQuery(ctx);
    const ts = await ctx.tenantScope();
    sendExcel(response, await exportOperateLogExcel(this.logs, ts, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private operateLogPageQuery(ctx: WebContext): OperateLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const bizId = query.long('bizId');
    const type = query.string('type');
    const subType = query.string('subType');
    const action = query.string('action');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    return { page, userId, bizId, type, subType, action, createTime };
  }
}
