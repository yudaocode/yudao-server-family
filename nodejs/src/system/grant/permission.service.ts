/**
 * 权限判定与菜单读取（PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl 里登录纵切用到的部分）。
 *
 * 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids）缓存 1 小时；这里每次查库，
 * 角色与授权变更提交后立即生效（与 Go、Rust 一致）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import type { DeptDataPermission } from '../../framework/datapermission/data-permission.js';
import { insertAudit } from '../../framework/db/columns.js';
import { readCommittedTransaction, transaction } from '../../framework/db/database.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { getLogger } from '../../framework/config/logger.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { DeptService } from '../dept/dept.service.js';
import type { Menu, Role } from '../entity/tables.js';
import { DataScope, ROLE_CODE_SUPER_ADMIN } from '../enums/index.js';
import { MENU_ID_ROOT } from '../entity/tables.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { UserRepository } from '../user/user.repository.js';
import { PermissionRepository } from './permission.repository.js';

const logger = getLogger('permission');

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
    @Inject(DeptService) private readonly depts: DeptService,
    @Inject(UserRepository) private readonly users: UserRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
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

  /**
   * PermissionServiceImpl#getDeptDataPermission（@DataPermission(enable = false)）：没有启用角色时只看本人；按角色的
   * 数据范围合并：全部、自定义部门（另加本人部门）、本部门、本部门及以下、仅本人。用户部门只查一次。
   */
  async getDeptDataPermission(scope: TenantScope, userId: bigint): Promise<DeptDataPermission> {
    const roles = await this.getEnableUserRoleList(scope, userId);
    let all = false;
    let self = false;
    // Java 的 HashSet 同样收下角色自定义范围里的 null 成员（拼条件时拆箱失败，见 DataPermissionScope）
    const deptIds = new Set<bigint | null>();
    if (roles.length === 0) {
      return { all, self: true, deptIds: [] };
    }
    let loaded = false;
    let userDeptId: bigint | null = null;
    const deptIdOf = async (): Promise<bigint | null> => {
      if (!loaded) {
        const user = await this.users.selectById(this.dataSource.manager, scope, userId);
        if (user === null) {
          throw new Error('数据权限的用户不存在');
        }
        loaded = true;
        userDeptId = user.deptId;
      }
      return userDeptId;
    };
    for (const role of roles) {
      switch (role.dataScope) {
        case null:
          break;
        case DataScope.ALL:
          all = true;
          break;
        case DataScope.DEPT_CUSTOM: {
          for (const id of role.dataScopeDeptIds ?? []) {
            deptIds.add(id);
          }
          const id = await deptIdOf();
          if (id !== null) {
            deptIds.add(id);
          }
          break;
        }
        case DataScope.DEPT_ONLY: {
          const id = await deptIdOf();
          if (id !== null) {
            deptIds.add(id);
          }
          break;
        }
        case DataScope.DEPT_AND_CHILD: {
          const id = await deptIdOf();
          if (id === null) {
            break;
          }
          for (const child of await this.depts.getChildDeptIdListFromCache(scope, id)) {
            deptIds.add(child);
          }
          deptIds.add(id);
          break;
        }
        case DataScope.SELF:
          self = true;
          break;
        default:
          logger.error({ userId: String(userId), roleId: String(role.id), dataScope: role.dataScope }, '数据范围无法处理');
      }
    }
    return { all, self, deptIds: [...deptIds] };
  }

  // ---------- 授权（PermissionServiceImpl） ----------

  /** PermissionServiceImpl#hasAnyRoles：用户的开启角色里有任一角色标识。 */
  async hasAnyRoles(scope: TenantScope, userId: bigint, ...codes: string[]): Promise<boolean> {
    if (codes.length === 0) {
      return true;
    }
    const roles = await this.getEnableUserRoleList(scope, userId);
    return roles.some((role) => codes.includes(role.code));
  }

  /** 当前租户可用的菜单编号（TenantServiceImpl#handleTenantMenu 的范围）。 */
  getTenantMenuIds(scope: TenantScope, manager?: EntityManager, lock = false): Promise<bigint[]> {
    return this.repository.selectTenantMenuIds(manager ?? this.dataSource.manager, scope, lock);
  }

  /** PermissionServiceImpl#assignRoleMenu：在调用方事务里按差集新增、删除角色的菜单授权；不校验角色与菜单是否存在。 */
  async assignRoleMenu(manager: EntityManager, scope: TenantScope, operator: bigint | null, roleId: bigint, menuIds: readonly bigint[]): Promise<void> {
    const wanted = hashSetOrder(menuIds);
    const current = hashSetOrder(await this.repository.selectRoleMenuIds(manager, scope, roleId));
    const audit = insertAudit(this.clock.format(new Date()), operator);
    await this.repository.insertRoleMenus(manager, scope, roleId, wanted.filter((id) => !current.includes(id)), audit);
    await this.repository.deleteRoleMenus(manager, scope, 'role_id', roleId, current.filter((id) => !wanted.includes(id)));
  }

  /**
   * PermissionController#assignRoleMenu：按当前租户的菜单范围过滤后授权。menuIds 为 null（显式 null）时 Java 在 removeIf
   * 上 NPE；null 成员在过滤时去掉。例外：租户套餐的历史菜单编号含 null 时，Java 的 `CollUtil.contains(套餐菜单, null)`
   * 为 true，请求里的 null 成员保留下来，插入 menu_id 为 NULL 的角色菜单失败、整体回滚，这里不写库直接按系统异常。
   *
   * 一致性（与 Go 相同的增强，Java 在事务外过滤）：READ_COMMITTED 事务里先对租户行、套餐行加共享锁再读菜单范围，
   * 然后写角色菜单，与并发的套餐缩减、租户换套餐串行。
   */
  assignRoleMenuInTenant(scope: TenantScope, operator: bigint | null, roleId: bigint, menuIds: ReadonlyArray<bigint | null> | null): Promise<void> {
    return readCommittedTransaction(this.dataSource, async (manager) => {
      const allowed = await this.repository.selectTenantMenuScope(manager, scope, true);
      if (menuIds === null) {
        throw new SystemError('menuIds 为 null');
      }
      if (allowed.hasNull && menuIds.includes(null)) {
        throw new SystemError('租户套餐菜单含 null，请求的 null 成员被保留（menu_id 不能为空）');
      }
      const filtered = menuIds.filter((id): id is bigint => id !== null && allowed.ids.includes(id));
      await this.assignRoleMenu(manager, scope, operator, roleId, filtered);
    });
  }

  /**
   * PermissionController#assignUserRole → assignUserRole（@DSTransactional）。
   * - roleIds 整体为 null（JSON 显式 null）：Java 的 CollUtil.subtract(null, 已有) 为 null 不新增、subtract(已有, null) 为全部
   *   已有角色，即按空集合撤回全部角色；
   * - roleIds 含 null 成员：Java 插入 role_id 为 NULL 的行失败、整体回滚，这里不写库直接按系统异常。
   */
  async assignAdminUserRole(scope: TenantScope, operator: bigint | null, userId: bigint, roleIds: ReadonlyArray<bigint | null> | null): Promise<void> {
    const wanted = roleIds ?? [];
    if (wanted.some((id) => id === null)) {
      throw new SystemError('分配用户角色的 roleIds 含 null 成员（role_id 不能为空）');
    }
    await transaction(this.dataSource, (manager) => this.assignUserRole(manager, scope, operator, userId, wanted as bigint[]));
  }

  /** PermissionServiceImpl#assignUserRole：在调用方事务里按差集新增、删除用户的角色；不校验用户与角色是否存在。 */
  async assignUserRole(manager: EntityManager, scope: TenantScope, operator: bigint | null, userId: bigint, roleIds: readonly bigint[]): Promise<void> {
    const wanted = hashSetOrder(roleIds);
    const current = hashSetOrder(await this.repository.selectUserRoleIds(manager, scope, userId));
    const audit = insertAudit(this.clock.format(new Date()), operator);
    await this.repository.insertUserRoles(manager, scope, userId, wanted.filter((id) => !current.includes(id)), audit);
    await this.repository.deleteUserRoles(manager, scope, 'user_id', userId, current.filter((id) => !wanted.includes(id)));
  }

  /** PermissionServiceImpl#processRoleDeleted。 */
  async processRoleDeleted(manager: EntityManager, scope: TenantScope, roleId: bigint): Promise<void> {
    await this.repository.deleteUserRoles(manager, scope, 'role_id', roleId, null);
    await this.repository.deleteRoleMenus(manager, scope, 'role_id', roleId, null);
  }

  /** PermissionServiceImpl#processMenuDeleted：system_role_menu 带租户，只删除当前租户的授权（与 Java 一致）。 */
  processMenuDeleted(manager: EntityManager, scope: TenantScope, menuId: bigint): Promise<void> {
    return this.repository.deleteRoleMenus(manager, scope, 'menu_id', menuId, null);
  }

  /** PermissionServiceImpl#processUserDeleted。 */
  processUserDeleted(manager: EntityManager, scope: TenantScope, userId: bigint): Promise<void> {
    return this.repository.deleteUserRoles(manager, scope, 'user_id', userId, null);
  }

  /** PermissionServiceImpl#getUserRoleIdListByRoleId（HashSet 顺序）。 */
  async getUserIdsByRoleId(scope: TenantScope, roleId: bigint): Promise<bigint[]> {
    return hashSetOrder(await this.repository.selectUserIdsByRoleId(this.dataSource.manager, scope, roleId));
  }

  /** PermissionServiceImpl#getUserRoleIdListByUserId（HashSet 顺序）。 */
  async getUserRoleIds(scope: TenantScope, userId: bigint, manager?: EntityManager): Promise<bigint[]> {
    return hashSetOrder(await this.repository.selectUserRoleIds(manager ?? this.dataSource.manager, scope, userId));
  }

  /** PermissionServiceImpl#getRoleMenuListByRoleId(roleId)：角色是超级管理员（不看状态）时为全部菜单。 */
  async getRoleMenuIds(scope: TenantScope, roleId: bigint, manager: EntityManager = this.dataSource.manager): Promise<bigint[]> {
    const [role] = await this.repository.selectRolesByIds(manager, scope, [roleId]);
    if (role !== undefined && role.code === ROLE_CODE_SUPER_ADMIN) {
      return hashSetOrder(await this.repository.selectAllMenuIds(manager));
    }
    return hashSetOrder(await this.repository.selectMenuIdsByRoleIds(manager, scope, [roleId]));
  }
}
