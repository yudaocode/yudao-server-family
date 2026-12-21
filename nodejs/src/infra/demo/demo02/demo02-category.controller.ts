import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import { type CommonResult, success } from '../../../framework/common/pojo/common-result.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../../framework/dict/dict-framework-utils.js';
import { JsonBody } from '../../../framework/web/binding/request-body.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../../framework/web/binding/request-params.js';
import { requirePermission, Route } from '../../../framework/web/route.js';
import { Ctx, type WebContext } from '../../../framework/web/web-context.js';
import { writeExcelDownload } from '../demo.common.js';
import { demo02CategoryResp, type Demo02CategoryRespVO, Demo02CategorySaveReqVO } from './demo02-category.dto.js';
import { exportDemo02CategoryExcel } from './demo02-category.excel.js';
import type { Demo02CategoryListQuery } from './demo02-category.repository.js';
import { Demo02CategoryService } from './demo02-category.service.js';

/** Demo02CategoryListReqVO（@Valid）：列表与导出共用。 */
function bindListQuery(ctx: WebContext): Demo02CategoryListQuery {
  const query = ctx.query();
  const name = query.string('name');
  const parentId = query.long('parentId');
  const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
  query.done();
  return { name, parentId, createTime };
}

@Controller()
export class Demo02CategoryController {
  constructor(
    @Inject(Demo02CategoryService) private readonly categories: Demo02CategoryService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: Demo02CategorySaveReqVO })
  @Route('POST', '/infra/demo02-category/create', requirePermission('infra:demo02-category:create'))
  async createDemo02Category(@Ctx() ctx: WebContext, @JsonBody(Demo02CategorySaveReqVO) req: Demo02CategorySaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.categories.createDemo02Category(ts, ctx.client().operator, req));
  }

  @ApiBody({ type: Demo02CategorySaveReqVO })
  @Route('PUT', '/infra/demo02-category/update', requirePermission('infra:demo02-category:update'))
  async updateDemo02Category(@Ctx() ctx: WebContext, @JsonBody(Demo02CategorySaveReqVO) req: Demo02CategorySaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.categories.updateDemo02Category(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo02-category/delete', requirePermission('infra:demo02-category:delete'))
  async deleteDemo02Category(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.categories.deleteDemo02Category(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo02-category/get', requirePermission('infra:demo02-category:query'))
  async getDemo02Category(@Ctx() ctx: WebContext): Promise<CommonResult<Demo02CategoryRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.categories.getDemo02Category(ts, id);
    return success(row === null ? null : demo02CategoryResp(row));
  }

  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'parentId', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/demo02-category/list', requirePermission('infra:demo02-category:query'))
  async getDemo02CategoryList(@Ctx() ctx: WebContext): Promise<CommonResult<Demo02CategoryRespVO[]>> {
    const req = bindListQuery(ctx);
    const ts = await ctx.tenantScope();
    return success((await this.categories.getDemo02CategoryList(ts, req)).map(demo02CategoryResp));
  }

  /** Java `@ApiAccessLog(operateType = EXPORT)`：访问日志的操作类型取路由表里的 EXPORT。 */
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'parentId', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/demo02-category/export-excel', requirePermission('infra:demo02-category:export'))
  async exportDemo02CategoryExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const req = bindListQuery(ctx);
    const ts = await ctx.tenantScope();
    const download = await exportDemo02CategoryExcel(this.categories, ts, req, { dicts: this.dictUtils.session(), clock: this.clock });
    writeExcelDownload(response, download);
  }
}
