/**
 * 角色表访问（RoleMapper 的管理部分）。system_role 带 tenant_id，不受部门数据权限约束。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  onlyRow,
  parseNullableLongSet,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** RoleDO。 */
export interface RoleRow {
  id: bigint;
  name: string;
  code: string;
  sort: number;
  status: number;
  type: number;
  remark: string | null;
  dataScope: number;
  /**
   * 按 Java HashSet 的遍历顺序；库里为 NULL 或空白时为 null。Java 写入的历史行可能含 null 成员（`[null]`、`[139,null]`），
   * 展示时原样返回（同 Java 的 JSON），数据范围只用有效编号（见 entity/tables.ts toRole）。
   */
  dataScopeDeptIds: Array<bigint | null> | null;
  createTime: Date;
}

const ROLE_COLUMNS = ['id', 'name', 'code', 'sort', 'status', 'type', 'remark', 'data_scope', 'data_scope_dept_ids', 'create_time'];

function toRoleRow(row: Row, clock: ZoneClock): RoleRow {
  const deptIds = parseNullableLongSet(row.data_scope_dept_ids);
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    code: String(row.code),
    sort: toInt(row.sort),
    status: toInt(row.status),
    type: toInt(row.type),
    remark: toStringOrNull(row.remark),
    dataScope: toInt(row.data_scope),
    dataScopeDeptIds: deptIds === null ? null : hashSetOrder(deptIds),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** RolePageReqVO。 */
export interface RolePageQuery {
  page: PageParam;
  name: string | null;
  code: string | null;
  status: number | null;
  createTime: TimeRange;
}

@Injectable()
export class RoleRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.ROLE, 'r'), ts, 'r'), 'r');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<RoleRow[]> {
    const rows = await query.select(selectColumns('r', ROLE_COLUMNS)).addOrderBy('r.id').getRawMany<Row>();
    return rows.map((row) => toRoleRow(row, clock));
  }

  /** RoleMapper#selectById / selectByName / selectByCode（selectOne）：多于一行时按系统异常。 */
  async selectOne(manager: EntityManager, ts: TenantScope, clock: ZoneClock, column: 'id' | 'name' | 'code', value: unknown): Promise<RoleRow | null> {
    const query = this.select(manager, ts).andWhere(`r.${column} = :value`, { value: sqlValue(value) }).limit(2);
    return onlyRow(await this.list(query, clock), `角色的 ${column}`);
  }

  selectByIds(manager: EntityManager, ts: TenantScope, clock: ZoneClock, ids: readonly bigint[]): Promise<RoleRow[]> {
    if (ids.length === 0) {
      return Promise.resolve([]);
    }
    return this.list(this.select(manager, ts).andWhere('r.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  selectAll(manager: EntityManager, ts: TenantScope, clock: ZoneClock, status: number | null): Promise<RoleRow[]> {
    return this.list(eqIfPresent(this.select(manager, ts), 'r.status', status), clock);
  }

  /** RoleMapper#selectPage：name、code 模糊，status 相等，create_time 区间，按 sort、id 升序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: RolePageQuery): Promise<PageResult<RoleRow>> {
    return selectPage(
      () => {
        const query = likeIfPresent(likeIfPresent(this.select(manager, ts), 'r.name', req.name), 'r.code', req.code);
        return betweenIfPresent(eqIfPresent(query, 'r.status', req.status), 'r.create_time', req.createTime);
      },
      selectColumns('r', ROLE_COLUMNS),
      [
        ['r.sort', 'ASC'],
        ['r.id', 'ASC'],
      ],
      req.page,
      (row) => toRoleRow(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.ROLE, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.ROLE), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除主行并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(Tables.ROLE), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }
}
