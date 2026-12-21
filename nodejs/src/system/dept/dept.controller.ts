import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { deptResp, type DeptRespVO, DeptSaveReqVO, deptSimple, type DeptSimpleRespVO } from './dept.dto.js';
import { DeptService } from './dept.service.js';

@Controller()
export class DeptController {
  constructor(@Inject(DeptService) private readonly depts: DeptService) {}

  @ApiBody({ type: DeptSaveReqVO })
  @Route('POST', '/system/dept/create', requirePermission('system:dept:create'))
  async createDept(@Ctx() ctx: WebContext, @JsonBody(DeptSaveReqVO) req: DeptSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success(await this.depts.createDept(ts, ds, ctx.client().operator, req));
  }

  @ApiBody({ type: DeptSaveReqVO })
  @Route('PUT', '/system/dept/update', requirePermission('system:dept:update'))
  async updateDept(@Ctx() ctx: WebContext, @JsonBody(DeptSaveReqVO) req: DeptSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.depts.updateDept(ts, ds, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/dept/delete', requirePermission('system:dept:delete'))
  async deleteDept(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.depts.deleteDept(ts, ds, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/dept/delete-list', requirePermission('system:dept:delete'))
  async deleteDeptList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.depts.deleteDeptList(ts, ds, ctx.client().operator, ids);
    return success(true);
  }

  /** DeptListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。 */
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/dept/list', requirePermission('system:dept:query'))
  async getDeptList(@Ctx() ctx: WebContext): Promise<CommonResult<DeptRespVO[]>> {
    const query = ctx.query();
    const name = query.string('name');
    const status = query.int('status');
    query.done();
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success((await this.depts.getDeptList(ts, ds, name, status)).map(deptResp));
  }

  @Route('GET', '/system/dept/list-all-simple', AUTHENTICATED)
  getSimpleDeptListAll(@Ctx() ctx: WebContext): Promise<CommonResult<DeptSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/dept/simple-list', AUTHENTICATED)
  getSimpleDeptList(@Ctx() ctx: WebContext): Promise<CommonResult<DeptSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<DeptSimpleRespVO[]>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success((await this.depts.getDeptList(ts, ds, null, CommonStatus.ENABLE)).map(deptSimple));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/dept/get', requirePermission('system:dept:query'))
  async getDept(@Ctx() ctx: WebContext): Promise<CommonResult<DeptRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const dept = await this.depts.getDept(ts, ds, id);
    return success(dept === null ? null : deptResp(dept));
  }
}
