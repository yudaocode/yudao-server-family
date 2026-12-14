/**
 * system_tenant 的访问（TenantMapper）。TenantDO 是 @TenantIgnore 的实体，没有 tenant_id 列，查询不加租户条件。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { notDeleted, sqlValue, toInt } from '../../framework/db/columns.js';
import { findInSet } from '../../framework/db/dialect.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { selectColumns, Tables, type Tenant, TENANT_COLUMNS, toTenant } from '../entity/tables.js';

@Injectable()
export class TenantRepository {
  constructor(@Inject(ZoneClock) private readonly clock: ZoneClock) {}

  private query(manager: EntityManager) {
    const query = manager.createQueryBuilder().select(selectColumns('t', TENANT_COLUMNS)).from(Tables.TENANT, 't');
    return notDeleted(query, 't');
  }

  private rows(rows: Record<string, unknown>[]): Tenant[] {
    return rows.map((row) => toTenant(row, this.clock));
  }

  /** TenantMapper#selectByName（selectOne）：取最多两行，由 service 判断多行。 */
  async selectByName(manager: EntityManager, name: string): Promise<Tenant[]> {
    return this.rows(
      await this.query(manager).andWhere('t.name = :name', { name }).orderBy('t.id').limit(2).getRawMany(),
    );
  }

  /** TenantMapper#selectById。 */
  async selectById(manager: EntityManager, id: bigint): Promise<Tenant | null> {
    const rows = this.rows(
      await this.query(manager).andWhere('t.id = :id', { id: sqlValue(id) }).limit(1).getRawMany(),
    );
    return rows[0] ?? null;
  }

  /** 租户的账号额度（TenantDO#accountCount）；租户不存在或已删除时为 null。 */
  async selectAccountCount(manager: EntityManager, id: bigint): Promise<number | null> {
    const row = await notDeleted(manager.createQueryBuilder().select('t.account_count', 'account_count').from(Tables.TENANT, 't'), 't')
      .andWhere('t.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Record<string, unknown>>();
    return row === undefined ? null : toInt(row.account_count);
  }

  /** TenantMapper#selectListByStatus。 */
  async selectListByStatus(manager: EntityManager, status: number): Promise<Tenant[]> {
    return this.rows(await this.query(manager).andWhere('t.status = :status', { status }).orderBy('t.id').getRawMany());
  }

  /** TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites")。 */
  async selectListByWebsite(manager: EntityManager, website: string): Promise<Tenant[]> {
    return this.rows(
      await this.query(manager)
        .andWhere(findInSet(manager, 'website', 't.websites'), { website })
        .orderBy('t.id')
        .getRawMany(),
    );
  }
}
