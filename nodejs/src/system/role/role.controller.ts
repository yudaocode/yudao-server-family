import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { roleResp, type RoleRespVO, RoleSaveReqVO } from './role.dto.js';
import { exportRoleExcel } from './role.excel.js';
import type { RolePageQuery } from './role.repository.js';
import { RoleService } from './role.service.js';

@Controller()
export class RoleController {
  constructor(
    @Inject(RoleService) private readonly roles: RoleService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: RoleSaveReqVO })
  @Route('POST', '/system/role/create', requirePermission('system:role:create'))
  async createRole(@Ctx() ctx: WebContext, @JsonBody(RoleSaveReqVO) req: RoleSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.roles.createAdminRole(ctx.operateRequest(), ts, req));
  }

  @ApiBody({ type: RoleSaveReqVO })
  @Route('PUT', '/system/role/update', requirePermission('system:role:update'))
  async updateRole(@Ctx() ctx: WebContext, @JsonBody(RoleSaveReqVO) req: RoleSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.roles.updateRole(ctx.operateRequest(), ts, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/role/delete', requirePermission('system:role:delete'))
  async deleteRole(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.roles.deleteRole(ctx.operateRequest(), ts, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/role/delete-list', requirePermission('system:role:delete'))
  async deleteRoleList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.roles.deleteRoleList(ctx.client().operator, ts, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/role/get', requirePermission('system:role:query'))
  async getRole(@Ctx() ctx: WebContext): Promise<CommonResult<RoleRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const role = await this.roles.getRole(ts, id);
    return success(role === null ? null : roleResp(role));
  }

  /** RolePageReqVO（接口参数没有 @Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/role/page', requirePermission('system:role:query'))
  async getRolePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<RoleRespVO>>> {
    const query = this.rolePageQuery(ctx, false);
    const ts = await ctx.tenantScope();
    const result = await this.roles.getRolePage(ts, query);
    return success({ list: result.list.map(roleResp), total: result.total });
  }

  /** RoleController#export（@Validated RolePageReqVO，权限 system:role:export）：与分页接口不同，页码、页大小要通过校验。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/role/export-excel', requirePermission('system:role:export'))
  async exportRole(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.rolePageQuery(ctx, true);
    const ts = await ctx.tenantScope();
    sendExcel(response, await exportRoleExcel(this.roles, ts, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private rolePageQuery(ctx: WebContext, validate: boolean): RolePageQuery {
    const query = ctx.query();
    const page = query.page(validate);
    const name = query.string('name');
    const code = query.string('code');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    return { page, name, code, status, createTime };
  }

  @Route('GET', '/system/role/list-all-simple', AUTHENTICATED)
  getSimpleRoleListAll(@Ctx() ctx: WebContext): Promise<CommonResult<RoleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/role/simple-list', AUTHENTICATED)
  getSimpleRoleList(@Ctx() ctx: WebContext): Promise<CommonResult<RoleRespVO[]>> {
    return this.simpleList(ctx);
  }

  /** Java 返回 RoleRespVO 列表（BeanUtils.toBean(list, RoleRespVO.class)）。 */
  private async simpleList(ctx: WebContext): Promise<CommonResult<RoleRespVO[]>> {
    const ts = await ctx.tenantScope();
    return success((await this.roles.getSimpleRoleList(ts)).map(roleResp));
  }
}
