/**
 * 示例联系人表访问（Demo01ContactMapper）。yudao_demo01_contact 带 tenant_id，按租户隔离。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import type { PageParam } from '../../../framework/common/pojo/page-param.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage, whereIn } from '../../../framework/db/where.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../../framework/web/binding/request-params.js';
import { demoColumns, DemoTables } from '../demo.common.js';

type Row = Record<string, unknown>;

/** Demo01ContactDO。 */
export interface Demo01Contact {
  id: bigint;
  name: string;
  sex: number;
  birthday: Date;
  description: string;
  avatar: string | null;
  createTime: Date;
}

const CONTACT_COLUMNS = ['id', 'name', 'sex', 'birthday', 'description', 'avatar', 'create_time'];

function toContact(row: Row, clock: ZoneClock): Demo01Contact {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    sex: toInt(row.sex),
    birthday: clock.parse(String(row.birthday)),
    description: String(row.description),
    avatar: toStringOrNull(row.avatar),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** Demo01ContactPageReqVO。 */
export interface Demo01ContactPageQuery {
  page: PageParam;
  name: string | null;
  sex: number | null;
  createTime: TimeRange;
}

@Injectable()
export class Demo01ContactRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(DemoTables.DEMO01_CONTACT, 'c'), ts, 'c'), 'c');
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Demo01Contact | null> {
    const query = this.select(manager, ts).andWhere('c.id = :id', { id: sqlValue(id) }).select(demoColumns('c', CONTACT_COLUMNS)).limit(1);
    const rows = await query.getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toContact(row, clock);
  }

  /** selectByIds（IN，按主键升序）；空集合不查（调用方先按 Java 的 `IN ()` 报系统异常）。 */
  async selectByIds(manager: EntityManager, ts: TenantScope, clock: ZoneClock, ids: readonly bigint[]): Promise<Demo01Contact[]> {
    if (ids.length === 0) {
      return [];
    }
    const query = whereIn(this.select(manager, ts), 'c.id', ids).select(demoColumns('c', CONTACT_COLUMNS)).orderBy('c.id');
    return (await query.getRawMany<Row>()).map((row) => toContact(row, clock));
  }

  /** Demo01ContactMapper#selectPage：name 模糊，sex 相等，createTime 区间，按 id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: Demo01ContactPageQuery): Promise<PageResult<Demo01Contact>> {
    return selectPage(
      () => betweenIfPresent(eqIfPresent(likeIfPresent(this.select(manager, ts), 'c.name', req.name), 'c.sex', req.sex), 'c.create_time', req.createTime),
      demoColumns('c', CONTACT_COLUMNS),
      [['c.id', 'DESC']],
      req.page,
      (row) => toContact(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DemoTables.DEMO01_CONTACT, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(DemoTables.DEMO01_CONTACT), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(DemoTables.DEMO01_CONTACT), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }
}
