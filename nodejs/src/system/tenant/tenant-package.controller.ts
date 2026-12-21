import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { TenantAdminService } from './tenant-admin.service.js';
import { packageResp, type TenantPackageRespVO, TenantPackageSaveReqVO, type TenantPackageSimpleRespVO } from './tenant.dto.js';

@Controller()
export class TenantPackageController {
  constructor(@Inject(TenantAdminService) private readonly admin: TenantAdminService) {}

  @ApiBody({ type: TenantPackageSaveReqVO })
  @Route('POST', '/system/tenant-package/create', requirePermission('system:tenant-package:create'))
  async createPackage(@Ctx() ctx: WebContext, @JsonBody(TenantPackageSaveReqVO) req: TenantPackageSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.admin.createTenantPackage(ctx.client().operator, req));
  }

  @ApiBody({ type: TenantPackageSaveReqVO })
  @Route('PUT', '/system/tenant-package/update', requirePermission('system:tenant-package:update'))
  async updatePackage(@Ctx() ctx: WebContext, @JsonBody(TenantPackageSaveReqVO) req: TenantPackageSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.admin.updateTenantPackage(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/tenant-package/delete', requirePermission('system:tenant-package:delete'))
  async deletePackage(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.admin.deleteTenantPackage(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/tenant-package/delete-list', requirePermission('system:tenant-package:delete'))
  async deletePackageList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.admin.deleteTenantPackageList(ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/tenant-package/get', requirePermission('system:tenant-package:query'))
  async getPackage(@Ctx() ctx: WebContext): Promise<CommonResult<TenantPackageRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const found = await this.admin.getTenantPackage(id);
    return success(found === null ? null : packageResp(found));
  }

  /** TenantPackagePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'remark', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/tenant-package/page', requirePermission('system:tenant-package:query'))
  async getPackagePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<TenantPackageRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const status = query.int('status');
    const remark = query.string('remark');
    const createTime = query.timeRange('createTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.done();
    await ctx.authorize();
    const result = await this.admin.getTenantPackagePage({ page, name, status, remark, createTime });
    return success({ list: result.list.map(packageResp), total: result.total });
  }

  @Route('GET', '/system/tenant-package/get-simple-list', AUTHENTICATED)
  getSimpleListLegacy(): Promise<CommonResult<TenantPackageSimpleRespVO[]>> {
    return this.simpleList();
  }

  @Route('GET', '/system/tenant-package/simple-list', AUTHENTICATED)
  getSimpleList(): Promise<CommonResult<TenantPackageSimpleRespVO[]>> {
    return this.simpleList();
  }

  private async simpleList(): Promise<CommonResult<TenantPackageSimpleRespVO[]>> {
    const rows = await this.admin.getTenantPackageListByStatus(CommonStatus.ENABLE);
    return success(rows.map((row) => ({ id: row.id, name: row.name })));
  }
}
