import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import { type CommonResult, success } from '../../../framework/common/pojo/common-result.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../../framework/dict/dict-framework-utils.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../../framework/web/binding/request-params.js';
import { JsonBody } from '../../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../../framework/web/route.js';
import { Ctx, type WebContext } from '../../../framework/web/web-context.js';
import { writeExcelDownload } from '../demo.common.js';
import { demo01ContactResp, type Demo01ContactRespVO, Demo01ContactSaveReqVO } from './demo01-contact.dto.js';
import { exportDemo01ContactExcel } from './demo01-contact.excel.js';
import type { Demo01ContactPageQuery } from './demo01-contact.repository.js';
import { Demo01ContactService } from './demo01-contact.service.js';

/** Demo01ContactPageReqVO（@Valid）：分页与导出共用。 */
function bindPageQuery(ctx: WebContext): Demo01ContactPageQuery {
  const query = ctx.query();
  const page = query.page(true);
  const name = query.string('name');
  const sex = query.int('sex');
  const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
  query.done();
  return { page, name, sex, createTime };
}

@Controller()
export class Demo01ContactController {
  constructor(
    @Inject(Demo01ContactService) private readonly contacts: Demo01ContactService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: Demo01ContactSaveReqVO })
  @Route('POST', '/infra/demo01-contact/create', requirePermission('infra:demo01-contact:create'))
  async createDemo01Contact(@Ctx() ctx: WebContext, @JsonBody(Demo01ContactSaveReqVO) req: Demo01ContactSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.contacts.createDemo01Contact(ts, ctx.client().operator, req));
  }

  @ApiBody({ type: Demo01ContactSaveReqVO })
  @Route('PUT', '/infra/demo01-contact/update', requirePermission('infra:demo01-contact:update'))
  async updateDemo01Contact(@Ctx() ctx: WebContext, @JsonBody(Demo01ContactSaveReqVO) req: Demo01ContactSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.contacts.updateDemo01Contact(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo01-contact/delete', requirePermission('infra:demo01-contact:delete'))
  async deleteDemo01Contact(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.contacts.deleteDemo01Contact(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/demo01-contact/delete-list', requirePermission('infra:demo01-contact:delete'))
  async deleteDemo0iContactList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.contacts.deleteDemo01ContactList(ts, ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo01-contact/get', requirePermission('infra:demo01-contact:query'))
  async getDemo01Contact(@Ctx() ctx: WebContext): Promise<CommonResult<Demo01ContactRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.contacts.getDemo01Contact(ts, id);
    return success(row === null ? null : demo01ContactResp(row));
  }

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/demo01-contact/page', requirePermission('infra:demo01-contact:query'))
  async getDemo01ContactPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<Demo01ContactRespVO>>> {
    const req = bindPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const result = await this.contacts.getDemo01ContactPage(ts, req);
    return success({ list: result.list.map(demo01ContactResp), total: result.total });
  }

  /** Java `@ApiAccessLog(operateType = EXPORT)`：访问日志的操作类型取路由表里的 EXPORT。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/demo01-contact/export-excel', requirePermission('infra:demo01-contact:export'))
  async exportDemo01ContactExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const req = bindPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const download = await exportDemo01ContactExcel(this.contacts, ts, req, { dicts: this.dictUtils.session(), clock: this.clock });
    writeExcelDownload(response, download);
  }
}
