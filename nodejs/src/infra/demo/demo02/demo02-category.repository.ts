/**
 * 示例分类表访问（Demo02CategoryMapper）。yudao_demo02_category 带 tenant_id，按租户隔离。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { executeUpdate, insertRow, markDeleted, notDeleted, sqlValue, toBigInt } from '../../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectCount } from '../../../framework/db/where.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../../framework/web/binding/request-params.js';
import { demoColumns, DemoTables } from '../demo.common.js';

type Row = Record<string, unknown>;

/** Demo02CategoryDO.PARENT_ID_ROOT：根分类的父编号。 */
export const DEMO02_PARENT_ID_ROOT = 0n;

/** Demo02CategoryDO。 */
export interface Demo02Category {
  id: bigint;
  name: string;
  parentId: bigint;
  createTime: Date;
}

const CATEGORY_COLUMNS = ['id', 'name', 'parent_id', 'create_time'];

function toCategory(row: Row, clock: ZoneClock): Demo02Category {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    parentId: toBigInt(row.parent_id),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** Demo02CategoryListReqVO。 */
export interface Demo02CategoryListQuery {
  name: string | null;
  parentId: bigint | null;
  createTime: TimeRange;
}

@Injectable()
export class Demo02CategoryRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(DemoTables.DEMO02_CATEGORY, 'c'), ts, 'c'), 'c');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<Demo02Category[]> {
    const rows = await query.select(demoColumns('c', CATEGORY_COLUMNS)).getRawMany<Row>();
    return rows.map((row) => toCategory(row, clock));
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Demo02Category | null> {
    return (await this.list(this.select(manager, ts).andWhere('c.id = :id', { id: sqlValue(id) }).limit(1), clock))[0] ?? null;
  }

  /** Demo02CategoryMapper#selectList：name 模糊，parentId 相等，createTime 区间，按 id 倒序。 */
  selectList(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: Demo02CategoryListQuery): Promise<Demo02Category[]> {
    const query = betweenIfPresent(eqIfPresent(likeIfPresent(this.select(manager, ts), 'c.name', req.name), 'c.parent_id', req.parentId), 'c.create_time', req.createTime);
    return this.list(query.orderBy('c.id', 'DESC'), clock);
  }

  /** selectByParentIdAndName（MyBatis-Plus selectOne）：多于一行时 Java 抛 TooManyResultsException，按系统异常。 */
  async selectByParentIdAndName(manager: EntityManager, ts: TenantScope, clock: ZoneClock, parentId: bigint, name: string): Promise<Demo02Category | null> {
    const query = this.select(manager, ts).andWhere('c.parent_id = :parentId', { parentId: sqlValue(parentId) }).andWhere('c.name = :name', { name }).orderBy('c.id').limit(2);
    const rows = await this.list(query, clock);
    if (rows.length > 1) {
      throw new SystemError('Demo02CategoryMapper#selectByParentIdAndName 查到多行（TooManyResultsException）');
    }
    return rows[0] ?? null;
  }

  selectCountByParentId(manager: EntityManager, ts: TenantScope, parentId: bigint): Promise<bigint> {
    return selectCount(this.select(manager, ts).andWhere('c.parent_id = :parentId', { parentId: sqlValue(parentId) }));
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DemoTables.DEMO02_CATEGORY, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(DemoTables.DEMO02_CATEGORY), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(DemoTables.DEMO02_CATEGORY), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }
}
