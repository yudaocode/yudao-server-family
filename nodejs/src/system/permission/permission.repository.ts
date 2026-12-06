/**
 * 角色、菜单与授权表的访问（UserRoleMapper、RoleMapper、RoleMenuMapper、MenuMapper）。
 * system_user_role、system_role、system_role_menu 带 tenant_id；system_menu 忽略租户（MenuDO 标注 @TenantIgnore）。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { notDeleted, sqlValue, toBigInt } from '../../framework/db/columns.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { type Menu, MENU_COLUMNS, type Role, selectColumns, Tables, toMenu, toRole } from '../entity/tables.js';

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
    const query = manager.createQueryBuilder().select(selectColumns('r', ['id', 'code', 'status'])).from(Tables.ROLE, 'r');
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
}
