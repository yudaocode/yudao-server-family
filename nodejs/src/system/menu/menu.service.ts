/**
 * 菜单管理（MenuServiceImpl）。system_menu 是 @TenantIgnore 的表；删除菜单时同一事务里删除当前租户内的角色菜单授权。
 *
 * 与 Java 的差异：不缓存菜单（Java @Cacheable permission_menu_ids），每次查库。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { transaction } from '../../framework/db/database.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { MenuType, ROLE_CODE_SUPER_ADMIN } from '../enums/index.js';
import { MENU_ID_ROOT } from '../entity/tables.js';
import { ErrorCodes } from '../enums/error-code.js';
import { type MenuSaveVO } from './menu.dto.js';
import { PermissionService } from '../grant/permission.service.js';
import { MenuRepository, type MenuRow } from './menu.repository.js';

function bit(value: boolean | null): number | null {
  return value === null ? null : value ? 1 : 0;
}

/** MenuServiceImpl#initMenuProperty：按钮的组件、组件名、图标、路由地址置空串。 */
function initMenuProperty(req: MenuSaveVO): void {
  if (req.type === MenuType.BUTTON) {
    req.component = '';
    req.componentName = '';
    req.icon = '';
    req.path = '';
  }
}

@Injectable()
export class MenuService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(MenuRepository) private readonly repository: MenuRepository,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private now(): string {
    return this.clock.format(new Date());
  }

  /** MenuServiceImpl#getMenu。 */
  getMenu(id: bigint, manager?: EntityManager): Promise<MenuRow | null> {
    return this.repository.selectOne(manager ?? this.dataSource.manager, this.clock, { id });
  }

  /** MenuServiceImpl#createMenu：可空的列为 null 时不写（取列默认值）。 */
  async createMenu(operator: bigint | null, req: MenuSaveVO): Promise<bigint> {
    await this.validateMenu(req, null);
    initMenuProperty(req);
    const values: Record<string, unknown> = {
      name: req.name,
      type: req.type,
      sort: req.sort,
      parent_id: req.parentId,
      status: req.status,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'permission', req.permission);
    setIfNotNull(values, 'path', req.path);
    setIfNotNull(values, 'icon', req.icon);
    setIfNotNull(values, 'component', req.component);
    setIfNotNull(values, 'component_name', req.componentName);
    setIfNotNull(values, 'visible', bit(req.visible));
    setIfNotNull(values, 'keep_alive', bit(req.keepAlive));
    setIfNotNull(values, 'always_show', bit(req.alwaysShow));
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.dataSource.manager, values));
  }

  /** MenuServiceImpl#updateMenu：只写非 null 的字段。 */
  async updateMenu(operator: bigint | null, req: MenuSaveVO): Promise<void> {
    const found = req.id === null ? null : await this.getMenu(req.id);
    if (found === null) {
      throw exception(ErrorCodes.MENU_NOT_EXISTS);
    }
    await this.validateMenu(req, req.id);
    initMenuProperty(req);
    const values: Record<string, unknown> = {
      name: req.name,
      type: req.type,
      sort: req.sort,
      parent_id: req.parentId,
      status: req.status,
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'permission', req.permission);
    setIfNotNull(values, 'path', req.path);
    setIfNotNull(values, 'icon', req.icon);
    setIfNotNull(values, 'component', req.component);
    setIfNotNull(values, 'component_name', req.componentName);
    setIfNotNull(values, 'visible', bit(req.visible));
    setIfNotNull(values, 'keep_alive', bit(req.keepAlive));
    setIfNotNull(values, 'always_show', bit(req.alwaysShow));
    await this.repository.updateById(this.dataSource.manager, found.id, values);
  }

  /** 父菜单校验、同一父菜单下名字查重、组件名查重（组件名为空白时跳过）。 */
  private async validateMenu(req: MenuSaveVO, id: bigint | null): Promise<void> {
    const parentId = req.parentId as bigint;
    await this.validateParentMenu(parentId, id);
    const byName = await this.repository.selectOne(this.dataSource.manager, this.clock, { parent_id: parentId, name: req.name });
    if (byName !== null && (id === null || byName.id !== id)) {
      throw exception(ErrorCodes.MENU_NAME_DUPLICATE);
    }
    if (isBlank(req.componentName)) {
      return;
    }
    const byComponent = await this.repository.selectOne(this.dataSource.manager, this.clock, { component_name: req.componentName });
    if (byComponent !== null && (id === null || byComponent.id !== id)) {
      throw exception(ErrorCodes.MENU_COMPONENT_NAME_DUPLICATE);
    }
  }

  /** MenuServiceImpl#validateParentMenu：父菜单存在，且是目录或菜单。 */
  private async validateParentMenu(parentId: bigint, childId: bigint | null): Promise<void> {
    if (parentId === MENU_ID_ROOT) {
      return;
    }
    if (childId !== null && parentId === childId) {
      throw exception(ErrorCodes.MENU_PARENT_ERROR);
    }
    const parent = await this.getMenu(parentId);
    if (parent === null) {
      throw exception(ErrorCodes.MENU_PARENT_NOT_EXISTS);
    }
    if (parent.type !== MenuType.DIR && parent.type !== MenuType.MENU) {
      throw exception(ErrorCodes.MENU_PARENT_NOT_DIR_OR_MENU);
    }
  }

  /** MenuServiceImpl#deleteMenu：先看子菜单再看是否存在；同一事务里删除当前租户内的角色菜单授权。 */
  deleteMenu(operator: bigint | null, ts: TenantScope, id: bigint): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      if ((await this.repository.countByParentId(manager, id)) > 0n) {
        throw exception(ErrorCodes.MENU_EXISTS_CHILDREN);
      }
      if ((await this.getMenu(id, manager)) === null) {
        throw exception(ErrorCodes.MENU_NOT_EXISTS);
      }
      await this.repository.deleteByIds(manager, [id], updateAudit(this.now(), operator));
      await this.permissions.processMenuDeleted(manager, ts, id);
    });
  }

  /**
   * MenuServiceImpl#deleteMenuList：不校验菜单是否存在。ids 含 null 成员时，Java 检查子菜单（parent_id = NULL 计数为 0）、
   * 删除之后在 processMenuDeleted(null) 的 @CacheEvict 上因缓存键为 null 失败，整体回滚，按系统异常返回。
   */
  deleteMenuList(operator: bigint | null, ts: TenantScope, list: LongList): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      for (const id of list.values) {
        if ((await this.repository.countByParentId(manager, id)) > 0n) {
          throw exception(ErrorCodes.MENU_EXISTS_CHILDREN);
        }
      }
      if (list.hasNull) {
        throw new SystemError('删除菜单的 ids 含 null 成员（缓存键为 null）');
      }
      await this.repository.deleteByIds(manager, list.values, updateAudit(this.now(), operator));
      for (const id of list.values) {
        await this.permissions.processMenuDeleted(manager, ts, id);
      }
    });
  }

  /**
   * MenuServiceImpl#getMenuListByTenant：登录用户在自己的租户里是超级管理员时返回全部，否则只保留当前租户（含切换后的
   * 访问租户）套餐里的菜单；结果按 sort 稳定排序（MenuController 排序）。
   */
  async getMenuListByTenant(ts: TenantScope, userId: bigint, userTenantId: bigint, name: string | null, status: number | null): Promise<MenuRow[]> {
    let menus = await this.repository.selectList(this.dataSource.manager, this.clock, name, status);
    const superAdmin = await this.permissions.hasAnyRoles(TenantScope.of(userTenantId), userId, ROLE_CODE_SUPER_ADMIN);
    if (!superAdmin) {
      const allowed = new Set(await this.permissions.getTenantMenuIds(ts));
      menus = menus.filter((menu) => allowed.has(menu.id));
    }
    return menus.sort((a, b) => a.sort - b.sort);
  }
}
