/**
 * 用户管理对 system_users 的访问（AdminUserMapper 的管理部分）。表带 tenant_id，并受部门数据权限约束
 * （DeptDataPermissionRule：dept_id 在范围内或 id 为本人）；每个方法都要租户作用域与数据权限作用域。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import type { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  onlyRow,
  parseLongSet,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, inIfPresent, likeIfPresent, selectCount, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** AdminUserDO。 */
export interface AdminUserRow {
  id: bigint;
  username: string;
  password: string;
  nickname: string;
  remark: string | null;
  deptId: bigint | null;
  /** 按 Java HashSet 的遍历顺序；库里为 NULL 或空白时为 null。 */
  postIds: bigint[] | null;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  avatar: string | null;
  status: number;
  loginIp: string | null;
  loginDate: Date | null;
  createTime: Date;
}

const USER_COLUMNS = [
  'id',
  'username',
  'password',
  'nickname',
  'remark',
  'dept_id',
  'post_ids',
  'email',
  'mobile',
  'sex',
  'avatar',
  'status',
  'login_ip',
  'login_date',
  'create_time',
];

function toAdminUserRow(row: Row, clock: ZoneClock): AdminUserRow {
  const postIds = parseLongSet(row.post_ids);
  return {
    id: toBigInt(row.id),
    username: String(row.username),
    password: String(row.password),
    nickname: String(row.nickname),
    remark: toStringOrNull(row.remark),
    deptId: toBigIntOrNull(row.dept_id),
    postIds: postIds === null ? null : hashSetOrder(postIds),
    email: toStringOrNull(row.email),
    mobile: toStringOrNull(row.mobile),
    sex: row.sex === null || row.sex === undefined ? null : toInt(row.sex),
    avatar: toStringOrNull(row.avatar),
    status: toInt(row.status),
    loginIp: toStringOrNull(row.login_ip),
    loginDate: row.login_date === null || row.login_date === undefined ? null : clock.parse(String(row.login_date)),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** UserPageReqVO 加上 service 换算出的部门、用户范围（null 为不限）。 */
export interface UserPageQuery {
  page: PageParam;
  username: string | null;
  mobile: string | null;
  status: number | null;
  createTime: TimeRange;
  deptIds: readonly bigint[] | null;
  userIds: readonly bigint[] | null;
}

@Injectable()
export class AdminUserRepository {
  private select(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope): SelectQueryBuilder<ObjectLiteral> {
    return ds.users(notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.USERS, 'u'), ts, 'u'), 'u'), 'u');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<AdminUserRow[]> {
    const rows = await query.select(selectColumns('u', USER_COLUMNS)).addOrderBy('u.id').getRawMany<Row>();
    return rows.map((row) => toAdminUserRow(row, clock));
  }

  /** AdminUserMapper#selectById / selectByUsername / selectByMobile / selectByEmail（selectOne）：多于一行时按系统异常。 */
  async selectOne(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    column: 'id' | 'username' | 'mobile' | 'email',
    value: unknown,
  ): Promise<AdminUserRow | null> {
    const query = this.select(manager, ts, ds).andWhere(`u.${column} = :value`, { value: sqlValue(value) }).limit(2);
    return onlyRow(await this.list(query, clock), `用户的 ${column}`);
  }

  /** 在事务里对范围内的用户行加排他锁，返回是否匹配到行（对应 Java updateById 的 matched rows）。 */
  async lockById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<boolean> {
    const row = await this.select(manager, ts, ds)
      .select('u.id', 'id')
      .andWhere('u.id = :id', { id: sqlValue(id) })
      .setLock('pessimistic_write')
      .getRawOne<Row>();
    return row !== undefined;
  }

  /** AdminUserMapper#selectCount()（受数据权限约束）。 */
  count(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope): Promise<bigint> {
    return selectCount(this.select(manager, ts, ds));
  }

  selectByIds(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, clock: ZoneClock, ids: readonly bigint[]): Promise<AdminUserRow[]> {
    if (ids.length === 0) {
      return Promise.resolve([]);
    }
    return this.list(this.select(manager, ts, ds).andWhere('u.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  /** AdminUserMapper#selectListByStatusAndDeptId。 */
  selectListByStatus(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    clock: ZoneClock,
    status: number,
    deptId: bigint | null,
  ): Promise<AdminUserRow[]> {
    const query = this.select(manager, ts, ds).andWhere('u.status = :status', { status });
    return this.list(eqIfPresent(query, 'u.dept_id', deptId), clock);
  }

  /** AdminUserMapper#selectListByNickname。 */
  selectListByNickname(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, clock: ZoneClock, nickname: string): Promise<AdminUserRow[]> {
    return this.list(likeIfPresent(this.select(manager, ts, ds), 'u.nickname', nickname), clock);
  }

  /** AdminUserMapper#selectPage：username、mobile 模糊，status 相等，create_time 区间，dept_id、id 范围，按 id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, clock: ZoneClock, req: UserPageQuery): Promise<PageResult<AdminUserRow>> {
    return selectPage(
      () => {
        let query = likeIfPresent(likeIfPresent(this.select(manager, ts, ds), 'u.username', req.username), 'u.mobile', req.mobile);
        query = betweenIfPresent(eqIfPresent(query, 'u.status', req.status), 'u.create_time', req.createTime);
        return inIfPresent(inIfPresent(query, 'u.dept_id', req.deptIds), 'u.id', req.userIds);
      },
      selectColumns('u', USER_COLUMNS),
      [['u.id', 'DESC']],
      req.page,
      (row) => toAdminUserRow(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.USERS, { ...values, tenant_id: ts.insertId() });
  }

  /** updateById：只更新范围内的未删除行，返回匹配的行数。 */
  updateById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = ds.users(notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.USERS), ts))).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }

  /** 逻辑删除范围内的一行并填充审计列（deleteById，audit 为 updateAudit 的结果），返回删除的行数。 */
  deleteById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint, audit: Record<string, string | null>): Promise<number> {
    const query = ds.users(applyTenant(manager.createQueryBuilder().update(Tables.USERS), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return markDeleted(query, audit);
  }
}
