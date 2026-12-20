import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { type LoginLogRespVO, LoginLogService } from './login-log.service.js';

/** 导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class LoginLogController {
  constructor(@Inject(LoginLogService) private readonly logs: LoginLogService) {}

  @Route('GET', '/system/login-log/get', requirePermission('system:login-log:query'))
  async getLoginLog(@Ctx() ctx: WebContext): Promise<CommonResult<LoginLogRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    return success(await this.logs.getLoginLog(ts, id));
  }

  /** LoginLogPageReqVO（@Valid）。 */
  @Route('GET', '/system/login-log/page', requirePermission('system:login-log:query'))
  async getLoginLogPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<LoginLogRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const userIp = query.string('userIp');
    const username = query.string('username');
    const status = query.bool('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    return success(await this.logs.getLoginLogPage(ts, { page, userIp, username, status, createTime }));
  }
}
