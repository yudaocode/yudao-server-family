/**
 * 角色、菜单与授权表的访问（UserRoleMapper、RoleMapper、RoleMenuMapper、MenuMapper）。
 * system_user_role、system_role、system_role_menu 带 tenant_id；system_menu 忽略租户（MenuDO 标注 @TenantIgnore）。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { insertRow, markDeleted, nonNullIds, notDeleted, parseNullableLongSet, sqlValue, toBigInt } from '../../framework/db/columns.js';
import { lockRows } from '../../framework/db/where.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { type Menu, MENU_COLUMNS, type Role, ROLE_AUTH_COLUMNS, selectColumns, Tables, toMenu, toRole } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** IN 列表分批大小，避免超长 SQL。 */
const IN_BATCH = 1000;

@Injectable()
export class PermissionRepository {
  async selectUserRoleIds(manager: EntityManager, scope: TenantScope, userId: bigint): Promise<bigint[]> {
    const query = manager.createQueryBuilder().select('ur.role_id', 'role_id').from(Tables.USER_ROLE, 'ur');
    const rows = await notDeleted(applyTenant(query, scope, 'ur'), 'ur')
      .andWhere('ur.user_id = :userId', { userId: sqlValue(userId) })
      .orderBy('ur.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.role_id));
  }

  async selectRolesByIds(manager: EntityManager, scope: TenantScope, ids: readonly bigint[]): Promise<Role[]> {
    if (ids.length === 0) {
      return [];
    }
    const query = manager.createQueryBuilder().select(selectColumns('r', ROLE_AUTH_COLUMNS)).from(Tables.ROLE, 'r');
    const rows = await notDeleted(applyTenant(query, scope, 'r'), 'r')
      .andWhere('r.id IN (:...ids)', { ids: sqlValue(ids) })
      .orderBy('r.id')
      .getRawMany<Row>();
    return rows.map(toRole);
  }

  async selectMenuIdsByRoleIds(manager: EntityManager, scope: TenantScope, roleIds: readonly bigint[]): Promise<bigint[]> {
    if (roleIds.length === 0) {
      return [];
    }
    const query = manager.createQueryBuilder().select('rm.menu_id', 'menu_id').from(Tables.ROLE_MENU, 'rm');
    const rows = await notDeleted(applyTenant(query, scope, 'rm'), 'rm')
      .andWhere('rm.role_id IN (:...roleIds)', { roleIds: sqlValue(roleIds) })
      .orderBy('rm.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.menu_id));
  }

  async existsRoleMenu(
    manager: EntityManager,
    scope: TenantScope,
    roleIds: readonly bigint[],
    menuIds: readonly bigint[],
  ): Promise<boolean> {
    if (roleIds.length === 0 || menuIds.length === 0) {
      return false;
    }
    const query = manager.createQueryBuilder().select('rm.id', 'id').from(Tables.ROLE_MENU, 'rm');
    const row = await notDeleted(applyTenant(query, scope, 'rm'), 'rm')
      .andWhere('rm.role_id IN (:...roleIds)', { roleIds: sqlValue(roleIds) })
      .andWhere('rm.menu_id IN (:...menuIds)', { menuIds: sqlValue(menuIds) })
      .limit(1)
      .getRawOne<Row>();
    return row !== undefined;
  }

  private menuQuery(manager: EntityManager) {
    return notDeleted(manager.createQueryBuilder().from(Tables.MENU, 'm'), 'm');
  }

  async selectAllMenuIds(manager: EntityManager): Promise<bigint[]> {
    const rows = await this.menuQuery(manager).select('m.id', 'id').orderBy('m.id').getRawMany<Row>();
    return rows.map((row) => toBigInt(row.id));
  }

  async selectMenuIdsByPermission(manager: EntityManager, permission: string): Promise<bigint[]> {
    const rows = await this.menuQuery(manager)
      .select('m.id', 'id')
      .andWhere('m.permission = :permission', { permission })
      .orderBy('m.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.id));
  }

  async selectMenusByIds(manager: EntityManager, ids: readonly bigint[]): Promise<Menu[]> {
    const menus: Menu[] = [];
    for (let start = 0; start < ids.length; start += IN_BATCH) {
      const batch = ids.slice(start, start + IN_BATCH);
      const rows = await this.menuQuery(manager)
        .select(selectColumns('m', MENU_COLUMNS))
        .andWhere('m.id IN (:...ids)', { ids: sqlValue(batch) })
        .orderBy('m.id')
        .getRawMany<Row>();
      menus.push(...rows.map(toMenu));
    }
    return menus;
  }

  // ---------- 授权的写入（PermissionServiceImpl） ----------

  private roleMenus(manager: EntityManager, scope: TenantScope) {
    return notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.ROLE_MENU), scope));
  }

  private userRoles(manager: EntityManager, scope: TenantScope) {
    return notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.USER_ROLE), scope));
  }

  /** 角色已授权的菜单编号（按主键顺序）。 */
  async selectRoleMenuIds(manager: EntityManager, scope: TenantScope, roleId: bigint): Promise<bigint[]> {
    const query = manager.createQueryBuilder().select('rm.menu_id', 'menu_id').from(Tables.ROLE_MENU, 'rm');
    const rows = await notDeleted(applyTenant(query, scope, 'rm'), 'rm')
      .andWhere('rm.role_id = :roleId', { roleId: sqlValue(roleId) })
      .orderBy('rm.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.menu_id));
  }

  /** 拥有某角色的用户编号（按主键顺序）。 */
  async selectUserIdsByRoleId(manager: EntityManager, scope: TenantScope, roleId: bigint): Promise<bigint[]> {
    const query = manager.createQueryBuilder().select('ur.user_id', 'user_id').from(Tables.USER_ROLE, 'ur');
    const rows = await notDeleted(applyTenant(query, scope, 'ur'), 'ur')
      .andWhere('ur.role_id = :roleId', { roleId: sqlValue(roleId) })
      .orderBy('ur.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.user_id));
  }

  async insertRoleMenus(manager: EntityManager, scope: TenantScope, roleId: bigint, menuIds: readonly bigint[], audit: Record<string, string | null>): Promise<void> {
    for (const menuId of menuIds) {
      await insertRow(manager, Tables.ROLE_MENU, { role_id: roleId, menu_id: menuId, ...audit, tenant_id: scope.insertId() });
    }
  }

  async insertUserRoles(manager: EntityManager, scope: TenantScope, userId: bigint, roleIds: readonly bigint[], audit: Record<string, string | null>): Promise<void> {
    for (const roleId of roleIds) {
      await insertRow(manager, Tables.USER_ROLE, { user_id: userId, role_id: roleId, ...audit, tenant_id: scope.insertId() });
    }
  }

  /** 逻辑删除角色菜单：column 为 role_id 或 menu_id；menuIds 非 null 时再限定菜单。 */
  async deleteRoleMenus(manager: EntityManager, scope: TenantScope, column: 'role_id' | 'menu_id', id: bigint, menuIds: readonly bigint[] | null): Promise<void> {
    if (menuIds !== null && menuIds.length === 0) {
      return;
    }
    const query = this.roleMenus(manager, scope).andWhere(`${column} = :id`, { id: sqlValue(id) });
    if (menuIds !== null) {
      query.andWhere('menu_id IN (:...menuIds)', { menuIds: sqlValue(menuIds) });
    }
    await markDeleted(query);
  }

  /** 逻辑删除用户角色：column 为 user_id 或 role_id；roleIds 非 null 时再限定角色。 */
  async deleteUserRoles(manager: EntityManager, scope: TenantScope, column: 'user_id' | 'role_id', id: bigint, roleIds: readonly bigint[] | null): Promise<void> {
    if (roleIds !== null && roleIds.length === 0) {
      return;
    }
    const query = this.userRoles(manager, scope).andWhere(`${column} = :id`, { id: sqlValue(id) });
    if (roleIds !== null) {
      query.andWhere('role_id IN (:...roleIds)', { roleIds: sqlValue(roleIds) });
    }
    await markDeleted(query);
  }

  /**
   * TenantServiceImpl#handleTenantMenu 的菜单范围：系统租户（套餐编号 0）为全部菜单，其它租户为套餐的菜单。租户或套餐
   * 不存在时 Java 抛 NPE，这里按系统异常。lock 时对租户行、套餐行加共享锁（FOR SHARE），与换套餐、改套餐菜单串行。
   */
  async selectTenantMenuIds(manager: EntityManager, scope: TenantScope, lock: boolean): Promise<bigint[]> {
    return (await this.selectTenantMenuScope(manager, scope, lock)).ids;
  }

  /**
   * 同 selectTenantMenuIds，另返回套餐的菜单编号是否含 null 成员（Java 写入的历史数据；系统租户为全部菜单，不含 null）。
   * Java 的 `CollUtil.contains(menuIds, null)` 对这种套餐为 true，请求里的 null 成员会被保留下来。
   */
  async selectTenantMenuScope(manager: EntityManager, scope: TenantScope, lock: boolean): Promise<{ ids: bigint[]; hasNull: boolean }> {
    if (scope.id === null) {
      throw new SystemError('没有租户上下文（TenantContextHolder.getRequiredTenantId）');
    }
    const tenantQuery = notDeleted(manager.createQueryBuilder().select('t.package_id', 'package_id').from(Tables.TENANT, 't'), 't')
      .andWhere('t.id = :id', { id: scope.id.toString() })
      .limit(1);
    const tenant = await (lock ? lockRows(tenantQuery, 'share') : tenantQuery).getRawOne<Row>();
    if (tenant === undefined) {
      throw new SystemError('当前租户不存在');
    }
    const packageId = toBigInt(tenant.package_id);
    if (packageId === 0n) {
      return { ids: await this.selectAllMenuIds(manager), hasNull: false };
    }
    const packageQuery = notDeleted(
      manager.createQueryBuilder().select('p.menu_ids', 'menu_ids').from(Tables.TENANT_PACKAGE, 'p'),
      'p',
    )
      .andWhere('p.id = :id', { id: packageId.toString() })
      .limit(1);
    const found = await (lock ? lockRows(packageQuery, 'share') : packageQuery).getRawOne<Row>();
    if (found === undefined) {
      throw new SystemError('租户套餐不存在');
    }
    // Java 写入的历史套餐可能含 null 成员：有效菜单范围只用非 null 编号（菜单编号不会是 null），另报告是否含 null
    const menuIds = parseNullableLongSet(found.menu_ids) ?? [];
    return { ids: nonNullIds(menuIds), hasNull: menuIds.includes(null) };
  }
}
