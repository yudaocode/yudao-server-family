import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import {
  PermissionAssignRoleDataScopeReqVO,
  PermissionAssignRoleMenuReqVO,
  PermissionAssignUserRoleReqVO,
} from './permission.dto.js';
import { PermissionService } from './permission.service.js';
import { RoleService } from '../role/role.service.js';

@Controller()
export class PermissionController {
  constructor(
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(RoleService) private readonly roles: RoleService,
  ) {}

  @ApiQuery({ name: 'roleId', type: 'integer' })
  @Route('GET', '/system/permission/list-role-menus', requirePermission('system:permission:assign-role-menu'))
  async getRoleMenuList(@Ctx() ctx: WebContext): Promise<CommonResult<bigint[]>> {
    const roleId = ctx.requiredLong('roleId');
    const ts = await ctx.tenantScope();
    return success(await this.permissions.getRoleMenuIds(ts, roleId));
  }

  /**
   * 按当前租户的套餐过滤菜单（系统租户过滤掉不存在的菜单）后授权，过滤与授权在同一事务里
   * （见 PermissionService#assignRoleMenuInTenant）。
   */
  @ApiBody({ type: PermissionAssignRoleMenuReqVO })
  @Route('POST', '/system/permission/assign-role-menu', requirePermission('system:permission:assign-role-menu'))
  async assignRoleMenu(
    @Ctx() ctx: WebContext,
    @JsonBody(PermissionAssignRoleMenuReqVO) req: PermissionAssignRoleMenuReqVO,
  ): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.permissions.assignRoleMenuInTenant(ts, ctx.client().operator, req.roleId as bigint, req.menuIds);
    return success(true);
  }

  @ApiBody({ type: PermissionAssignRoleDataScopeReqVO })
  @Route('POST', '/system/permission/assign-role-data-scope', requirePermission('system:permission:assign-role-data-scope'))
  async assignRoleDataScope(
    @Ctx() ctx: WebContext,
    @JsonBody(PermissionAssignRoleDataScopeReqVO) req: PermissionAssignRoleDataScopeReqVO,
  ): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.roles.updateRoleDataScope(ctx.client().operator, ts, req.roleId as bigint, req.dataScope as number, req.dataScopeDeptIds);
    return success(true);
  }

  @ApiQuery({ name: 'userId', type: 'integer' })
  @Route('GET', '/system/permission/list-user-roles', requirePermission('system:permission:assign-user-role'))
  async listAdminRoles(@Ctx() ctx: WebContext): Promise<CommonResult<bigint[]>> {
    const userId = ctx.requiredLong('userId');
    const ts = await ctx.tenantScope();
    return success(await this.permissions.getUserRoleIds(ts, userId));
  }

  @ApiBody({ type: PermissionAssignUserRoleReqVO })
  @Route('POST', '/system/permission/assign-user-role', requirePermission('system:permission:assign-user-role'))
  async assignUserRole(
    @Ctx() ctx: WebContext,
    @JsonBody(PermissionAssignUserRoleReqVO) req: PermissionAssignUserRoleReqVO,
  ): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.permissions.assignAdminUserRole(ts, ctx.client().operator, req.userId as bigint, req.roleIds);
    return success(true);
  }
}
