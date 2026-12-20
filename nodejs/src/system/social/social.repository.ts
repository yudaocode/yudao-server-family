/**
 * 社交客户端、社交用户与社交绑定的表访问（SocialClientMapper、SocialUserMapper、SocialUserBindMapper）。三张表都继承
 * BaseDO 而未标 @TenantIgnore，按租户隔离。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, sqlValue, toBigInt, toInt, toStringOrNull } from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** SocialClientDO。 */
export interface SocialClientRow {
  id: bigint;
  name: string;
  socialType: number;
  userType: number;
  clientId: string;
  clientSecret: string;
  agentId: string | null;
  publicKey: string | null;
  status: number;
  createTime: Date;
}

export const SOCIAL_CLIENT_COLUMNS = [
  'id',
  'name',
  'social_type',
  'user_type',
  'client_id',
  'client_secret',
  'agent_id',
  'public_key',
  'status',
  'create_time',
];

function toClient(row: Row, clock: ZoneClock): SocialClientRow {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    socialType: toInt(row.social_type),
    userType: toInt(row.user_type),
    clientId: String(row.client_id),
    clientSecret: String(row.client_secret),
    agentId: toStringOrNull(row.agent_id),
    publicKey: toStringOrNull(row.public_key),
    status: toInt(row.status),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** SocialUserDO。 */
export interface SocialUserRow {
  id: bigint;
  type: number;
  openid: string;
  token: string | null;
  rawTokenInfo: string;
  nickname: string;
  avatar: string | null;
  rawUserInfo: string;
  code: string;
  state: string | null;
  createTime: Date;
  updateTime: Date;
}

export const SOCIAL_USER_COLUMNS = [
  'id',
  'type',
  'openid',
  'token',
  'raw_token_info',
  'nickname',
  'avatar',
  'raw_user_info',
  'code',
  'state',
  'create_time',
  'update_time',
];

function toUser(row: Row, clock: ZoneClock): SocialUserRow {
  return {
    id: toBigInt(row.id),
    type: toInt(row.type),
    openid: String(row.openid),
    token: toStringOrNull(row.token),
    rawTokenInfo: String(row.raw_token_info),
    nickname: String(row.nickname),
    avatar: toStringOrNull(row.avatar),
    rawUserInfo: String(row.raw_user_info),
    code: String(row.code),
    state: toStringOrNull(row.state),
    createTime: clock.parse(String(row.create_time)),
    updateTime: clock.parse(String(row.update_time)),
  };
}

export const SOCIAL_USER_BIND_COLUMNS = ['id', 'user_id', 'user_type', 'social_type', 'social_user_id'];

/** SocialClientPageReqVO。 */
export interface SocialClientPageQuery {
  page: PageParam;
  name: string | null;
  socialType: number | null;
  userType: number | null;
  clientId: string | null;
  status: number | null;
}

/** SocialUserPageReqVO。 */
export interface SocialUserPageQuery {
  page: PageParam;
  type: number | null;
  nickname: string | null;
  openid: string | null;
  createTime: TimeRange;
}

@Injectable()
export class SocialRepository {
  // ========== 社交客户端 ==========

  private clients(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_CLIENT, 'c'), ts, 'c'), 'c').select(
      selectColumns('c', SOCIAL_CLIENT_COLUMNS),
    );
  }

  async selectClientById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<SocialClientRow | null> {
    const row = await this.clients(manager, ts)
      .andWhere('c.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toClient(row, clock);
  }

  /** 同一用户类型、平台的第一行（按编号升序，管理侧唯一性校验）。 */
  async selectFirstClient(
    manager: EntityManager,
    ts: TenantScope,
    clock: ZoneClock,
    userType: number,
    socialType: number,
  ): Promise<SocialClientRow | null> {
    const row = await this.clients(manager, ts)
      .andWhere('c.social_type = :socialType AND c.user_type = :userType', { socialType, userType })
      .orderBy('c.id', 'ASC')
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toClient(row, clock);
  }

  /** SocialClientMapper#selectBySocialTypeAndUserType（selectOne）：多于一行时按系统异常（Java TooManyResultsException）。 */
  async selectOneClient(
    manager: EntityManager,
    ts: TenantScope,
    clock: ZoneClock,
    userType: number,
    socialType: number,
  ): Promise<SocialClientRow | null> {
    const rows = await this.clients(manager, ts)
      .andWhere('c.social_type = :socialType AND c.user_type = :userType', { socialType, userType })
      .orderBy('c.id', 'ASC')
      .limit(2)
      .getRawMany<Row>();
    if (rows.length > 1) {
      throw new SystemError('社交客户端 有多行');
    }
    return rows[0] === undefined ? null : toClient(rows[0], clock);
  }

  /** SocialClientMapper#selectPage：name、clientId 模糊，socialType、userType、status 精确，按 id 倒序。 */
  selectClientPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: SocialClientPageQuery): Promise<PageResult<SocialClientRow>> {
    return selectPage(
      () => {
        let query = likeIfPresent(notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_CLIENT, 'c'), ts, 'c'), 'c'), 'c.name', req.name);
        query = eqIfPresent(query, 'c.social_type', req.socialType);
        query = eqIfPresent(query, 'c.user_type', req.userType);
        query = likeIfPresent(query, 'c.client_id', req.clientId);
        return eqIfPresent(query, 'c.status', req.status);
      },
      selectColumns('c', SOCIAL_CLIENT_COLUMNS),
      [['c.id', 'DESC']],
      req.page,
      (row) => toClient(row, clock),
    );
  }

  insertClient(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SOCIAL_CLIENT, { ...values, tenant_id: ts.insertId() });
  }

  updateClientById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.SOCIAL_CLIENT), ts)).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列。 */
  deleteClientByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(Tables.SOCIAL_CLIENT), ts).andWhere('id IN (:...ids)', {
      ids: sqlValue(ids),
    });
    return markDeleted(query, audit);
  }

  // ========== 社交用户 ==========

  private users(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_USER, 's'), ts, 's'), 's').select(
      selectColumns('s', SOCIAL_USER_COLUMNS),
    );
  }

  async selectUserById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint, lock = false): Promise<SocialUserRow | null> {
    let query = this.users(manager, ts)
      .andWhere('s.id = :id', { id: sqlValue(id) })
      .limit(1);
    if (lock) {
      query = query.setLock('pessimistic_write');
    }
    const row = await query.getRawOne<Row>();
    return row === undefined ? null : toUser(row, clock);
  }

  /** 按 type + openid 取编号最小的一条。 */
  async selectUserByTypeAndOpenid(
    manager: EntityManager,
    ts: TenantScope,
    clock: ZoneClock,
    type: number,
    openid: string,
  ): Promise<SocialUserRow | null> {
    const row = await this.users(manager, ts)
      .andWhere('s.type = :type AND s.openid = :openid', { type, openid })
      .orderBy('s.id', 'ASC')
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toUser(row, clock);
  }

  async selectUsersByIds(manager: EntityManager, ts: TenantScope, clock: ZoneClock, ids: readonly bigint[]): Promise<SocialUserRow[]> {
    if (ids.length === 0) {
      return [];
    }
    const rows = await this.users(manager, ts)
      .andWhere('s.id IN (:...ids)', { ids: sqlValue(ids) })
      .orderBy('s.id', 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toUser(row, clock));
  }

  /** SocialUserMapper#selectPage：type 精确，nickname、openid 模糊，createTime 区间，按 id 倒序。 */
  selectUserPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: SocialUserPageQuery): Promise<PageResult<SocialUserRow>> {
    return selectPage(
      () => {
        let query = eqIfPresent(notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_USER, 's'), ts, 's'), 's'), 's.type', req.type);
        query = likeIfPresent(query, 's.nickname', req.nickname);
        query = likeIfPresent(query, 's.openid', req.openid);
        return betweenIfPresent(query, 's.create_time', req.createTime);
      },
      selectColumns('s', SOCIAL_USER_COLUMNS),
      [['s.id', 'DESC']],
      req.page,
      (row) => toUser(row, clock),
    );
  }

  insertUser(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SOCIAL_USER, { ...values, tenant_id: ts.insertId() });
  }

  updateUserById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.SOCIAL_USER), ts)).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }

  // ========== 社交绑定 ==========

  /** SocialUserBindMapper#selectByUserTypeAndSocialUserId（selectOne）：多于一行时按系统异常。 */
  async selectOneBindUserId(manager: EntityManager, ts: TenantScope, userType: number, socialUserId: bigint): Promise<bigint | null> {
    const rows = await notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_USER_BIND, 'b'), ts, 'b'), 'b')
      .select(['b.user_id AS user_id'])
      .andWhere('b.user_type = :userType AND b.social_user_id = :socialUserId', { userType, socialUserId: sqlValue(socialUserId) })
      .limit(2)
      .getRawMany<Row>();
    if (rows.length > 1) {
      throw new SystemError('社交绑定 有多行');
    }
    return rows[0] === undefined ? null : toBigInt(rows[0].user_id);
  }

  async selectBindSocialUserIds(manager: EntityManager, ts: TenantScope, userId: bigint, userType: number): Promise<bigint[]> {
    const rows = await notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_USER_BIND, 'b'), ts, 'b'), 'b')
      .select(['b.social_user_id AS social_user_id'])
      .andWhere('b.user_id = :userId AND b.user_type = :userType', { userId: sqlValue(userId), userType })
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.social_user_id));
  }

  /** 按条件逻辑删除（delete(Wrapper)），只改 deleted 列：该社交用户已有的绑定。 */
  deleteBindsBySocialUser(manager: EntityManager, ts: TenantScope, userType: number, socialUserId: bigint): Promise<number> {
    const query = applyTenant(manager.createQueryBuilder().update(Tables.SOCIAL_USER_BIND), ts).andWhere(
      'user_type = :userType AND social_user_id = :socialUserId',
      { userType, socialUserId: sqlValue(socialUserId) },
    );
    return markDeleted(query);
  }

  /** 按条件逻辑删除，只改 deleted 列：用户在同一平台的绑定。 */
  deleteBindsByUserAndSocialType(manager: EntityManager, ts: TenantScope, userType: number, userId: bigint, socialType: number): Promise<number> {
    const query = applyTenant(manager.createQueryBuilder().update(Tables.SOCIAL_USER_BIND), ts).andWhere(
      'user_type = :userType AND user_id = :userId AND social_type = :socialType',
      { userType, userId: sqlValue(userId), socialType },
    );
    return markDeleted(query);
  }

  insertBind(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SOCIAL_USER_BIND, { ...values, tenant_id: ts.insertId() });
  }
}
