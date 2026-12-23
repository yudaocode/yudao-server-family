/**
 * 菜单表访问（MenuMapper 的管理部分）。system_menu 是 @TenantIgnore 的表，所有租户共用。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, onlyRow, sqlValue } from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, selectCount } from '../../framework/db/where.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { type Menu, MENU_COLUMNS, selectColumns, Tables, toMenu } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** MenuDO（含创建时间）。 */
export interface MenuRow extends Menu {
  createTime: Date;
}

@Injectable()
export class MenuRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.MENU, 'm'), 'm');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<MenuRow[]> {
    const rows = await query
      .select([...selectColumns('m', MENU_COLUMNS), 'm.create_time AS create_time'])
      .addOrderBy('m.id')
      .getRawMany<Row>();
    return rows.map((row) => ({ ...toMenu(row), createTime: clock.parse(String(row.create_time)) }));
  }

  /** MenuMapper#selectById / selectByParentIdAndName / selectByComponentName（selectOne）：多于一行时按系统异常。 */
  async selectOne(manager: EntityManager, clock: ZoneClock, conditions: Readonly<Record<string, unknown>>): Promise<MenuRow | null> {
    let query = this.select(manager);
    for (const [column, value] of Object.entries(conditions)) {
      query = query.andWhere(`m.${column} = :${column}`, { [column]: sqlValue(value) });
    }
    return onlyRow(await this.list(query.limit(2), clock), '菜单');
  }

  /** MenuMapper#selectList(MenuListReqVO)：name 模糊、status 相等，按主键取出。 */
  selectList(manager: EntityManager, clock: ZoneClock, name: string | null, status: number | null): Promise<MenuRow[]> {
    return this.list(eqIfPresent(likeIfPresent(this.select(manager), 'm.name', name), 'm.status', status), clock);
  }

  countByParentId(manager: EntityManager, parentId: bigint): Promise<bigint> {
    return selectCount(this.select(manager).andWhere('m.parent_id = :parentId', { parentId: sqlValue(parentId) }));
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.MENU, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.MENU)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除主行并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(Tables.MENU).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
