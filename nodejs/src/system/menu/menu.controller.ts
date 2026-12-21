import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import type { MenuRow } from './menu.repository.js';
import { MenuService } from './menu.service.js';
import { menuResp, type MenuRespVO, MenuSaveVO, type MenuSimpleRespVO } from './menu.dto.js';
import { filterDisableMenus } from '../grant/permission.service.js';

/** system_menu 是 @TenantIgnore 的表；创建、修改、查询单个菜单只鉴权，删除与列表按当前租户。 */
@Controller()
export class MenuController {
  constructor(@Inject(MenuService) private readonly menus: MenuService) {}

  @ApiBody({ type: MenuSaveVO })
  @Route('POST', '/system/menu/create', requirePermission('system:menu:create'))
  async createMenu(@Ctx() ctx: WebContext, @JsonBody(MenuSaveVO) req: MenuSaveVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.menus.createMenu(ctx.client().operator, req));
  }

  @ApiBody({ type: MenuSaveVO })
  @Route('PUT', '/system/menu/update', requirePermission('system:menu:update'))
  async updateMenu(@Ctx() ctx: WebContext, @JsonBody(MenuSaveVO) req: MenuSaveVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.menus.updateMenu(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/menu/delete', requirePermission('system:menu:delete'))
  async deleteMenu(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.menus.deleteMenu(ctx.client().operator, ts, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/menu/delete-list', requirePermission('system:menu:delete'))
  async deleteMenuList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.menus.deleteMenuList(ctx.client().operator, ts, ids);
    return success(true);
  }

  /** MenuListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。 */
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/menu/list', requirePermission('system:menu:query'))
  async getMenuList(@Ctx() ctx: WebContext): Promise<CommonResult<MenuRespVO[]>> {
    const query = ctx.query();
    const name = query.string('name');
    const status = query.int('status');
    query.done();
    return success((await this.menusByTenant(ctx, name, status)).map(menuResp));
  }

  @Route('GET', '/system/menu/list-all-simple', AUTHENTICATED)
  getSimpleMenuListAll(@Ctx() ctx: WebContext): Promise<CommonResult<MenuSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/menu/simple-list', AUTHENTICATED)
  getSimpleMenuList(@Ctx() ctx: WebContext): Promise<CommonResult<MenuSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/menu/get', requirePermission('system:menu:query'))
  async getMenu(@Ctx() ctx: WebContext): Promise<CommonResult<MenuRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const menu = await this.menus.getMenu(id);
    return success(menu === null ? null : menuResp(menu));
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<MenuSimpleRespVO[]>> {
    const menus = filterDisableMenus(await this.menusByTenant(ctx, null, CommonStatus.ENABLE));
    return success(menus.map((menu) => ({ id: menu.id, name: menu.name, parentId: menu.parentId, type: menu.type })));
  }

  private async menusByTenant(ctx: WebContext, name: string | null, status: number | null): Promise<MenuRow[]> {
    const ts = await ctx.tenantScope();
    const user = ctx.requireLoginUser();
    return this.menus.getMenuListByTenant(ts, user.id, user.tenantId, name, status);
  }
}
