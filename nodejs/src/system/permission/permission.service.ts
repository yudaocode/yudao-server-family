/**
 * 权限判定与菜单读取（PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl 里登录纵切用到的部分）。
 *
 * 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids）缓存 1 小时；这里每次查库，
 * 角色与授权变更提交后立即生效（与 Go、Rust 一致）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { Menu, Role } from '../entity/tables.js';
import { CommonStatus, MENU_ID_ROOT, ROLE_CODE_SUPER_ADMIN } from '../enums.js';
import { PermissionRepository } from './permission.repository.js';

function distinct(ids: readonly bigint[]): bigint[] {
  return [...new Set(ids)];
}

/** 去掉禁用的角色。 */
export function enableRoles(roles: readonly Role[]): Role[] {
  return roles.filter((role) => role.status === CommonStatus.ENABLE);
}

function hasAnySuperAdmin(roles: readonly Role[]): boolean {
  return roles.some((role) => role.code === ROLE_CODE_SUPER_ADMIN);
}

/** MenuServiceImpl#filterDisableMenus：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。 */
export function filterDisableMenus(menus: readonly Menu[]): Menu[] {
  const byId = new Map(menus.map((menu) => [menu.id, menu]));
  const cache = new Map<bigint, boolean>();
  const disabled = (menu: Menu, depth: number): boolean => {
    const cached = cache.get(menu.id);
    if (cached !== undefined) {
      return cached;
    }
    let result: boolean;
    if (menu.status === CommonStatus.DISABLE || depth > byId.size) {
      result = true;
    } else if (menu.parentId === MENU_ID_ROOT) {
      result = false;
    } else {
      const parent = byId.get(menu.parentId);
      result = parent === undefined || disabled(parent, depth + 1);
    }
    cache.set(menu.id, result);
    return result;
  };
  return menus.filter((menu) => !disabled(menu, 0));
}

@Injectable()
export class PermissionService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(PermissionRepository) private readonly repository: PermissionRepository,
  ) {}

  /** PermissionServiceImpl#getUserRoleIdListByUserId。 */
  async getUserRoleIdListByUserId(scope: TenantScope, userId: bigint): Promise<bigint[]> {
    return distinct(await this.repository.selectUserRoleIds(this.dataSource.manager, scope, userId));
  }

  /** RoleServiceImpl#getRoleList(ids)。 */
  getRoleList(scope: TenantScope, ids: readonly bigint[]): Promise<Role[]> {
    return this.repository.selectRolesByIds(this.dataSource.manager, scope, ids);
  }

  /** 用户的启用角色（getEnableUserRoleListByUserIdFromCache）。 */
  async getEnableUserRoleList(scope: TenantScope, userId: bigint): Promise<Role[]> {
    const ids = await this.getUserRoleIdListByUserId(scope, userId);
    return enableRoles(await this.getRoleList(scope, ids));
  }

  /**
   * PermissionServiceImpl#hasAnyPermissions：权限为空时通过；没有启用角色时拒绝；任一权限对应的菜单授予了用户任一
   * 角色时通过；否则看是否有超级管理员角色。不看菜单状态（与 Java 一致）。
   */
  async hasAnyPermissions(scope: TenantScope, userId: bigint, permissions: readonly string[]): Promise<boolean> {
    if (permissions.length === 0) {
      return true;
    }
    const roles = await this.getEnableUserRoleList(scope, userId);
    if (roles.length === 0) {
      return false;
    }
    const roleIds = roles.map((role) => role.id);
    const manager = this.dataSource.manager;
    for (const permission of permissions) {
      const menuIds = await this.repository.selectMenuIdsByPermission(manager, permission);
      if (await this.repository.existsRoleMenu(manager, scope, roleIds, menuIds)) {
        return true;
      }
    }
    return hasAnySuperAdmin(roles);
  }

  /** PermissionServiceImpl#getRoleMenuListByRoleId：超级管理员取全部菜单，否则取角色授予的菜单。 */
  async getRoleMenuListByRoleId(scope: TenantScope, roles: readonly Role[]): Promise<bigint[]> {
    if (roles.length === 0) {
      return [];
    }
    if (hasAnySuperAdmin(roles)) {
      return this.repository.selectAllMenuIds(this.dataSource.manager);
    }
    const ids = await this.repository.selectMenuIdsByRoleIds(
      this.dataSource.manager,
      scope,
      roles.map((role) => role.id),
    );
    return distinct(ids);
  }

  /** MenuServiceImpl#getMenuList(ids)。 */
  async getMenuList(ids: readonly bigint[]): Promise<Menu[]> {
    if (ids.length === 0) {
      return [];
    }
    return this.repository.selectMenusByIds(this.dataSource.manager, ids);
  }
}
