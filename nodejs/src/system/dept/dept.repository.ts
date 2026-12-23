/**
 * 部门表访问（DeptMapper）。system_dept 带 tenant_id，并受部门数据权限（id 列）约束：查询、计数、更新与删除都加
 * 租户与数据权限两种条件。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  onlyRow,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, selectCount } from '../../framework/db/where.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** DeptDO.PARENT_ID_ROOT：根部门的父编号。 */
export const DEPT_PARENT_ID_ROOT = 0n;

/** DeptDO。 */
export interface Dept {
  id: bigint;
  name: string;
  parentId: bigint;
  sort: number;
  leaderUserId: bigint | null;
  phone: string | null;
  email: string | null;
  status: number;
  createTime: Date;
}

const DEPT_COLUMNS = ['id', 'name', 'parent_id', 'sort', 'leader_user_id', 'phone', 'email', 'status', 'create_time'];

function toDept(row: Row, clock: ZoneClock): Dept {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    parentId: toBigInt(row.parent_id),
    sort: toInt(row.sort),
    leaderUserId: toBigIntOrNull(row.leader_user_id),
    phone: toStringOrNull(row.phone),
    email: toStringOrNull(row.email),
    status: toInt(row.status),
    createTime: clock.parse(String(row.create_time)),
  };
}

@Injectable()
export class DeptRepository {
  private select(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope): SelectQueryBuilder<ObjectLiteral> {
    const query = manager.createQueryBuilder().from(Tables.DEPT, 'd');
    return ds.dept(notDeleted(applyTenant(query, ts, 'd'), 'd'), 'd');
  }

  private update(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope): UpdateQueryBuilder<ObjectLiteral> {
    return ds.dept(notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.DEPT), ts)));
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<Dept[]> {
    const rows = await query.select(selectColumns('d', DEPT_COLUMNS)).orderBy('d.id').getRawMany<Row>();
    return rows.map((row) => toDept(row, clock));
  }

  async selectById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, clock: ZoneClock, id: bigint): Promise<Dept | null> {
    const rows = await this.list(this.select(manager, ts, ds).andWhere('d.id = :id', { id: sqlValue(id) }).limit(1), clock);
    return rows[0] ?? null;
  }

  async selectByIds(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    ids: readonly bigint[],
  ): Promise<Dept[]> {
    if (ids.length === 0) {
      return [];
    }
    return this.list(this.select(manager, ts, ds).andWhere('d.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  /** DeptMapper#selectList(DeptListReqVO)：MyBatis 不排序，这里按主键取出后由 service 按 sort 稳定排序。 */
  selectList(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    name: string | null,
    status: number | null,
  ): Promise<Dept[]> {
    const query = eqIfPresent(likeIfPresent(this.select(manager, ts, ds), 'd.name', name), 'd.status', status);
    return this.list(query, clock);
  }

  /** DeptMapper#selectByParentIdAndName（selectOne）：多于一行时按系统异常。 */
  async selectByParentIdAndName(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    parentId: bigint,
    name: string,
  ): Promise<Dept | null> {
    const query = this.select(manager, ts, ds)
      .andWhere('d.parent_id = :parentId', { parentId: sqlValue(parentId) })
      .andWhere('d.name = :name', { name })
      .limit(2);
    return onlyRow(await this.list(query, clock), 'DeptMapper#selectByParentIdAndName');
  }

  selectCountByParentId(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, parentId: bigint): Promise<bigint> {
    return selectCount(this.select(manager, ts, ds).andWhere('d.parent_id = :parentId', { parentId: sqlValue(parentId) }));
  }

  async selectListByParentIds(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    parentIds: readonly bigint[],
  ): Promise<Dept[]> {
    if (parentIds.length === 0) {
      return [];
    }
    return this.list(this.select(manager, ts, ds).andWhere('d.parent_id IN (:...parentIds)', { parentIds: sqlValue(parentIds) }), clock);
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.DEPT, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, ts, ds).andWhere('id = :id', { id: sqlValue(id) }), values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  async deleteByIds(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    ids: readonly bigint[],
    audit: Record<string, string | null>,
  ): Promise<number> {
    if (ids.length === 0) {
      return 0;
    }
    return markDeleted(this.update(manager, ts, ds).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
