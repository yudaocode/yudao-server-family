/**
 * 参数配置表访问（ConfigMapper）。infra_config 的 ConfigDO 标注 @TenantIgnore，表没有 tenant_id，所有租户共用同一份配置。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  bitToBoolean,
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';

export const CONFIG_TABLE = 'infra_config';

type Row = Record<string, unknown>;

/** ConfigDO。 */
export interface Config {
  id: bigint;
  category: string;
  type: number;
  name: string;
  configKey: string;
  value: string;
  visible: boolean;
  remark: string | null;
  createTime: Date;
}

const CONFIG_COLUMNS = ['id', 'category', 'type', 'name', 'config_key', 'value', 'visible', 'remark', 'create_time'];

function toConfig(row: Row, clock: ZoneClock): Config {
  return {
    id: toBigInt(row.id),
    category: String(row.category),
    type: toInt(row.type),
    name: String(row.name),
    configKey: String(row.config_key),
    value: String(row.value),
    visible: bitToBoolean(row.visible),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

function columns(): string[] {
  return CONFIG_COLUMNS.map((column) => `c.${column} AS ${column}`);
}

/** ConfigPageReqVO。 */
export interface ConfigPageQuery {
  page: PageParam;
  name: string | null;
  key: string | null;
  type: number | null;
  createTime: TimeRange;
}

@Injectable()
export class ConfigRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(CONFIG_TABLE, 'c'), 'c');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<Config[]> {
    const rows = await query.select(columns()).orderBy('c.id').getRawMany<Row>();
    return rows.map((row) => toConfig(row, clock));
  }

  /** 按列取主键最小的若干行。 */
  selectBy(manager: EntityManager, clock: ZoneClock, column: 'id' | 'config_key', value: unknown, limit: number): Promise<Config[]> {
    return this.list(this.select(manager).andWhere(`c.${column} = :value`, { value: sqlValue(value) }).limit(limit), clock);
  }

  selectByIds(manager: EntityManager, clock: ZoneClock, ids: readonly bigint[]): Promise<Config[]> {
    if (ids.length === 0) {
      return Promise.resolve([]);
    }
    return this.list(this.select(manager).andWhere('c.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  /** ConfigMapper#selectPage：name、config_key 模糊，type 相等，create_time 区间，按 id 倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: ConfigPageQuery): Promise<PageResult<Config>> {
    return selectPage(
      () => {
        const query = likeIfPresent(likeIfPresent(this.select(manager), 'c.name', req.name), 'c.config_key', req.key);
        return betweenIfPresent(eqIfPresent(query, 'c.type', req.type), 'c.create_time', req.createTime);
      },
      columns(),
      [['c.id', 'DESC']],
      req.page,
      (row) => toConfig(row, clock),
    );
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, CONFIG_TABLE, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(CONFIG_TABLE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(CONFIG_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
