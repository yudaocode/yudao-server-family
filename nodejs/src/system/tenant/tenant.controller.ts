import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { invalidParam } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { PERMIT_ALL_TENANT_IGNORE, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import type { TenantPageQuery } from './tenant-admin.repository.js';
import { TenantAdminService } from './tenant-admin.service.js';
import { tenantResp, type TenantRespVO as FullTenantRespVO, TenantSaveReqVO } from './tenant.dto.js';
import { exportTenantExcel } from './tenant.excel.js';
import { TenantService } from './tenant.service.js';

/** TenantRespVO：登录前接口只填 id、name，其余字段输出 null（字段顺序同 Java）。 */
interface TenantRespVO {
  id: bigint;
  name: string;
  contactName: null;
  contactMobile: null;
  status: null;
  websites: null;
  packageId: null;
  expireTime: null;
  accountCount: null;
  createTime: null;
}

function simpleTenant(id: bigint, name: string): TenantRespVO {
  return {
    id,
    name,
    contactName: null,
    contactMobile: null,
    status: null,
    websites: null,
    packageId: null,
    expireTime: null,
    accountCount: null,
    createTime: null,
  };
}

const WEBSITE_PATTERN = /^[a-zA-Z0-9.-]+(:\d{1,5})?$/;

@Controller()
export class TenantController {
  constructor(
    @Inject(TenantService) private readonly tenants: TenantService,
    @Inject(TenantAdminService) private readonly admin: TenantAdminService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  /** 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName（@PermitAll + @TenantIgnore）。 */
  @ApiQuery({ name: 'name', type: 'string' })
  @Route('GET', '/system/tenant/get-id-by-name', PERMIT_ALL_TENANT_IGNORE)
  async getTenantIdByName(@Ctx() ctx: WebContext): Promise<CommonResult<bigint | null>> {
    const name = ctx.requiredString('name');
    const tenant = await this.tenants.getTenantByName(name);
    return success(tenant === null ? null : tenant.id);
  }

  /** 获取开启状态的租户精简列表。Java：TenantController#getTenantSimpleList。 */
  @Route('GET', '/system/tenant/simple-list', PERMIT_ALL_TENANT_IGNORE)
  async getTenantSimpleList(): Promise<CommonResult<TenantRespVO[]>> {
    const tenants = await this.tenants.getTenantListByStatus(CommonStatus.ENABLE);
    return success(tenants.map((tenant) => simpleTenant(tenant.id, tenant.name)));
  }

  /** 使用域名获得租户；不存在或已禁用时 data 为 null。Java：TenantController#getTenantByWebsite。 */
  @ApiQuery({ name: 'website', type: 'string' })
  @Route('GET', '/system/tenant/get-by-website', PERMIT_ALL_TENANT_IGNORE)
  async getTenantByWebsite(@Ctx() ctx: WebContext): Promise<CommonResult<TenantRespVO | null>> {
    const website = ctx.requiredString('website');
    if (!WEBSITE_PATTERN.test(website)) {
      throw invalidParam('网站域名格式不正确');
    }
    const tenant = await this.tenants.getTenantByWebsite(website);
    if (tenant === null || tenant.status === CommonStatus.DISABLE) {
      return success(null);
    }
    return success(simpleTenant(tenant.id, tenant.name));
  }

  /**
   * AppTenantController#getTenantByWebsite：@PermitAll + @TenantIgnore，校验与查询同管理端；AppTenantRespVO 为 {id, name}。
   */
  @ApiQuery({ name: 'website', type: 'string' })
  @Route('GET', '/app-api/system/tenant/get-by-website', PERMIT_ALL_TENANT_IGNORE, { api: false })
  async getAppTenantByWebsite(@Ctx() ctx: WebContext): Promise<CommonResult<{ id: bigint; name: string } | null>> {
    const website = ctx.requiredString('website');
    if (!WEBSITE_PATTERN.test(website)) {
      throw invalidParam('网站域名格式不正确');
    }
    const tenant = await this.tenants.getTenantByWebsite(website);
    if (tenant === null || tenant.status === CommonStatus.DISABLE) {
      return success(null);
    }
    return success({ id: tenant.id, name: tenant.name });
  }

  // ---------- 管理接口：租户表忽略租户，绑定参数之后只判定权限码 ----------

  @ApiBody({ type: TenantSaveReqVO })
  @Route('POST', '/system/tenant/create', requirePermission('system:tenant:create'))
  async createTenant(@Ctx() ctx: WebContext, @JsonBody(TenantSaveReqVO) req: TenantSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.admin.createTenant(ctx.operateRequest(), req));
  }

  @ApiBody({ type: TenantSaveReqVO })
  @Route('PUT', '/system/tenant/update', requirePermission('system:tenant:update'))
  async updateTenant(@Ctx() ctx: WebContext, @JsonBody(TenantSaveReqVO) req: TenantSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.admin.updateTenant(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/tenant/delete', requirePermission('system:tenant:delete'))
  async deleteTenant(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.admin.deleteTenant(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/tenant/delete-list', requirePermission('system:tenant:delete'))
  async deleteTenantList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.admin.deleteTenantList(ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/tenant/get', requirePermission('system:tenant:query'))
  async getTenant(@Ctx() ctx: WebContext): Promise<CommonResult<FullTenantRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const tenant = await this.admin.getTenant(id);
    return success(tenant === null ? null : tenantResp(tenant));
  }

  /** TenantPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'contactName', type: 'string', required: false })
  @ApiQuery({ name: 'contactMobile', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/tenant/page', requirePermission('system:tenant:query'))
  async getTenantPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<FullTenantRespVO>>> {
    const query = this.tenantPageQuery(ctx);
    await ctx.authorize();
    const result = await this.admin.getTenantPage(query);
    return success({ list: result.list.map(tenantResp), total: result.total });
  }

  /** TenantController#exportTenantExcel（@Valid TenantPageReqVO，权限 system:tenant:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'contactName', type: 'string', required: false })
  @ApiQuery({ name: 'contactMobile', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/tenant/export-excel', requirePermission('system:tenant:export'))
  async exportTenantExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.tenantPageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportTenantExcel(this.admin, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private tenantPageQuery(ctx: WebContext): TenantPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const contactName = query.string('contactName');
    const contactMobile = query.string('contactMobile');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.done();
    return { page, name, contactName, contactMobile, status, createTime };
  }
}
