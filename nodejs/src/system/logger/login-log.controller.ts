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
import { exportLoginLogExcel } from './login-log.excel.js';
import { type LoginLogPageQuery, type LoginLogRespVO, LoginLogService } from './login-log.service.js';

@Controller()
export class LoginLogController {
  constructor(
    @Inject(LoginLogService) private readonly logs: LoginLogService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/login-log/get', requirePermission('system:login-log:query'))
  async getLoginLog(@Ctx() ctx: WebContext): Promise<CommonResult<LoginLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    return success(await this.logs.getLoginLog(ts, id));
  }

  /** LoginLogPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userIp', type: 'string', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'boolean', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/login-log/page', requirePermission('system:login-log:query'))
  async getLoginLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<LoginLogRespVO>>> {
    const query = this.loginLogPageQuery(ctx);
    const ts = await ctx.tenantScope();
    return success(await this.logs.getLoginLogPage(ts, query));
  }

  /** LoginLogController#exportLoginLog（@Valid LoginLogPageReqVO，权限 system:login-log:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userIp', type: 'string', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'boolean', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/login-log/export-excel', requirePermission('system:login-log:export'))
  async exportLoginLog(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.loginLogPageQuery(ctx);
    const ts = await ctx.tenantScope();
    sendExcel(response, await exportLoginLogExcel(this.logs, ts, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private loginLogPageQuery(ctx: WebContext): LoginLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const userIp = query.string('userIp');
    const username = query.string('username');
    const status = query.bool('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    return { page, userIp, username, status, createTime };
  }
}
