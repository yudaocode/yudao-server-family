/**
 * 数据源配置表访问（DataSourceConfigMapper）。DataSourceConfigDO 标注 @TenantIgnore，表没有 tenant_id。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, sqlValue, toBigInt, toStringOrNull } from '../../framework/db/columns.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';

export const DATA_SOURCE_CONFIG_TABLE = 'infra_data_source_config';
export const DATA_SOURCE_CONFIG_COLUMNS = ['id', 'name', 'url', 'username', 'password', 'create_time'];

type Row = Record<string, unknown>;

/** DataSourceConfigDO（password 为库里的密文）。 */
export interface DataSourceConfigRow {
  id: bigint;
  name: string;
  url: string;
  username: string;
  password: string | null;
  createTime: Date;
}

function toRow(row: Row, clock: ZoneClock): DataSourceConfigRow {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    url: String(row.url),
    username: String(row.username),
    password: toStringOrNull(row.password),
    createTime: clock.parse(String(row.create_time)),
  };
}

function columns(): string[] {
  return DATA_SOURCE_CONFIG_COLUMNS.map((column) => `d.${column} AS ${column}`);
}

@Injectable()
export class DataSourceConfigRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(DATA_SOURCE_CONFIG_TABLE, 'd'), 'd');
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<DataSourceConfigRow | null> {
    const row = await this.select(manager)
      .select(columns())
      .andWhere('d.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toRow(row, clock);
  }

  /** selectList：按编号顺序。 */
  async selectList(manager: EntityManager, clock: ZoneClock): Promise<DataSourceConfigRow[]> {
    const rows = await this.select(manager).select(columns()).orderBy('d.id', 'ASC').getRawMany<Row>();
    return rows.map((row) => toRow(row, clock));
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DATA_SOURCE_CONFIG_TABLE, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(DATA_SOURCE_CONFIG_TABLE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）；空集合不执行。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(DATA_SOURCE_CONFIG_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
