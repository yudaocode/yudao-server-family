import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { roleResp, type RoleRespVO, RoleSaveReqVO } from './role.dto.js';
import { RoleService } from './role.service.js';

/** 导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class RoleController {
  constructor(@Inject(RoleService) private readonly roles: RoleService) {}

  @Route('POST', '/system/role/create', requirePermission('system:role:create'))
  async createRole(@Ctx() ctx: WebContext, @JsonBody(RoleSaveReqVO) req: RoleSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.roles.createAdminRole(ctx.operateRequest(), ts, req));
  }

  @Route('PUT', '/system/role/update', requirePermission('system:role:update'))
  async updateRole(@Ctx() ctx: WebContext, @JsonBody(RoleSaveReqVO) req: RoleSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.roles.updateRole(ctx.operateRequest(), ts, req);
    return success(true);
  }

  @Route('DELETE', '/system/role/delete', requirePermission('system:role:delete'))
  async deleteRole(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.roles.deleteRole(ctx.operateRequest(), ts, id);
    return success(true);
  }

  @Route('DELETE', '/system/role/delete-list', requirePermission('system:role:delete'))
  async deleteRoleList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.roles.deleteRoleList(ctx.client().operator, ts, ids);
    return success(true);
  }

  @Route('GET', '/system/role/get', requirePermission('system:role:query'))
  async getRole(@Ctx() ctx: WebContext): Promise<CommonResult<RoleRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const role = await this.roles.getRole(ts, id);
    return success(role === null ? null : roleResp(role));
  }

  /** RolePageReqVO（接口参数没有 @Valid）。 */
  @Route('GET', '/system/role/page', requirePermission('system:role:query'))
  async getRolePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<RoleRespVO>>> {
    const query = ctx.query();
    const page = query.page(false);
    const name = query.string('name');
    const code = query.string('code');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.roles.getRolePage(ts, { page, name, code, status, createTime });
    return success({ list: result.list.map(roleResp), total: result.total });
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
