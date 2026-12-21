/**
 * 访问令牌与刷新令牌表的访问（OAuth2AccessTokenMapper、OAuth2RefreshTokenMapper）。两张表都带 tenant_id。
 *
 * 按令牌值全局识别时用 GLOBAL_LOOKUP，依据是 Java OAuth2AccessTokenMapper#selectByAccessToken、
 * OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore（上传文件等请求可能不带 tenant-id，令牌值本身
 * 全局唯一）。刷新、登出只在令牌所属租户内进行，见 oauth2-token.service.ts。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import {
  affectedRows,
  auditColumns,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  updateAudit,
} from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, param, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { applyTenant, TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import {
  ACCESS_TOKEN_COLUMNS,
  type OAuth2AccessToken,
  type OAuth2RefreshToken,
  REFRESH_TOKEN_COLUMNS,
  selectColumns,
  Tables,
  toAccessToken,
  toRefreshToken,
} from '../entity/tables.js';

export const GLOBAL_LOOKUP = TenantScope.ignore(
  '按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore',
);

type Row = Record<string, unknown>;

/** OAuth2AccessTokenPageReqVO。 */
export interface AccessTokenPageQuery {
  page: PageParam;
  userId: bigint | null;
  userType: number | null;
  clientId: string | null;
}

/** 分页列出的访问令牌（OAuth2AccessTokenRespVO 用到的列）。 */
export interface AccessTokenPageRow {
  id: bigint;
  accessToken: string;
  refreshToken: string;
  userId: bigint;
  userType: number;
  clientId: string;
  createTime: Date;
  expiresTime: Date;
}

const ACCESS_TOKEN_PAGE_COLUMNS = ['id', 'access_token', 'refresh_token', 'user_id', 'user_type', 'client_id', 'create_time', 'expires_time'];

@Injectable()
export class OAuth2TokenRepository {
  constructor(@Inject(ZoneClock) private readonly clock: ZoneClock) {}

  private refreshQuery(manager: EntityManager, scope: TenantScope) {
    const query = manager
      .createQueryBuilder()
      .select(selectColumns('r', REFRESH_TOKEN_COLUMNS))
      .from(Tables.OAUTH2_REFRESH_TOKEN, 'r');
    return notDeleted(applyTenant(query, scope, 'r'), 'r');
  }

  private accessQuery(manager: EntityManager, scope: TenantScope) {
    const query = manager
      .createQueryBuilder()
      .select(selectColumns('a', ACCESS_TOKEN_COLUMNS))
      .from(Tables.OAUTH2_ACCESS_TOKEN, 'a');
    return notDeleted(applyTenant(query, scope, 'a'), 'a');
  }

  /** 按刷新令牌值查找；lock 时加排他锁（调用方事务里）。 */
  async selectRefreshToken(
    manager: EntityManager,
    scope: TenantScope,
    token: string,
    lock: boolean,
  ): Promise<OAuth2RefreshToken | null> {
    let query = this.refreshQuery(manager, scope).andWhere('r.refresh_token = :token', { token }).orderBy('r.id').limit(1);
    if (lock) {
      query = query.setLock('pessimistic_write');
    }
    const row = await query.getRawOne<Row>();
    return row ? toRefreshToken(row, this.clock) : null;
  }

  /** 按访问令牌值查找。 */
  async selectAccessToken(manager: EntityManager, scope: TenantScope, token: string): Promise<OAuth2AccessToken | null> {
    const row = await this.accessQuery(manager, scope)
      .andWhere('a.access_token = :token', { token })
      .orderBy('a.id')
      .limit(1)
      .getRawOne<Row>();
    return row ? toAccessToken(row, this.clock) : null;
  }

  /** 加锁读取同一刷新令牌下的访问令牌（当前读，能看到刚提交的令牌）。 */
  async selectAccessTokensByRefreshTokenForUpdate(
    manager: EntityManager,
    scope: TenantScope,
    refreshToken: string,
  ): Promise<OAuth2AccessToken[]> {
    const rows = await this.accessQuery(manager, scope)
      .andWhere('a.refresh_token = :refreshToken', { refreshToken })
      .orderBy('a.id')
      .setLock('pessimistic_write')
      .getRawMany<Row>();
    return rows.map((row) => toAccessToken(row, this.clock));
  }

  /** OAuth2AccessTokenMapper#selectPage：user_id、user_type 相等，client_id 模糊，只列未过期的（expires_time > now），按 id 倒序。 */
  selectAccessTokenPage(
    manager: EntityManager,
    scope: TenantScope,
    req: AccessTokenPageQuery,
  ): Promise<PageResult<AccessTokenPageRow>> {
    const now = this.clock.format(new Date());
    return selectPage(
      () => {
        const query = eqIfPresent(this.accessQuery(manager, scope), 'a.user_id', req.userId);
        eqIfPresent(query, 'a.user_type', req.userType);
        likeIfPresent(query, 'a.client_id', req.clientId);
        const name = param();
        return query.andWhere(`a.expires_time > :${name}`, { [name]: now });
      },
      selectColumns('a', ACCESS_TOKEN_PAGE_COLUMNS),
      [['a.id', 'DESC']],
      req.page,
      (row) => ({
        id: toBigInt(row.id),
        accessToken: String(row.access_token),
        refreshToken: String(row.refresh_token),
        userId: toBigInt(row.user_id),
        userType: toInt(row.user_type),
        clientId: String(row.client_id),
        createTime: this.clock.parse(String(row.create_time)),
        expiresTime: this.clock.parse(String(row.expires_time)),
      }),
    );
  }

  /** 令牌行是否仍在（未删除）。 */
  async existsAccessToken(manager: EntityManager, scope: TenantScope, id: bigint): Promise<boolean> {
    const row = await this.accessQuery(manager, scope).andWhere('a.id = :id', { id: sqlValue(id) }).limit(1).getRawOne<Row>();
    return row !== undefined;
  }

  /** 插入刷新令牌；operator 为本次请求的登录用户（creator、updater），匿名为 null。 */
  insertRefreshToken(manager: EntityManager, token: Omit<OAuth2RefreshToken, 'id'>, operator: bigint | null): Promise<bigint> {
    const now = this.clock.format(new Date());
    return insertRow(manager, Tables.OAUTH2_REFRESH_TOKEN, {
      user_id: token.userId,
      refresh_token: token.refreshToken,
      user_type: token.userType,
      client_id: token.clientId,
      scopes: token.scopes,
      expires_time: this.clock.format(token.expiresTime),
      create_time: now,
      update_time: now,
      ...auditColumns(operator),
      tenant_id: token.tenantId,
    });
  }

  /** 插入访问令牌，审计字段同 insertRefreshToken。 */
  insertAccessToken(manager: EntityManager, token: Omit<OAuth2AccessToken, 'id'>, operator: bigint | null): Promise<bigint> {
    const now = this.clock.format(new Date());
    return insertRow(manager, Tables.OAUTH2_ACCESS_TOKEN, {
      user_id: token.userId,
      user_type: token.userType,
      user_info: token.userInfo,
      access_token: token.accessToken,
      refresh_token: token.refreshToken,
      client_id: token.clientId,
      scopes: token.scopes,
      expires_time: this.clock.format(token.expiresTime),
      create_time: now,
      update_time: now,
      ...auditColumns(operator),
      tenant_id: token.tenantId,
    });
  }

  /** 删除时的审计列（MyBatis-Plus deleteById/deleteByIds 的填充）：update_time 取应用时钟，updater 为登录用户，匿名为 NULL。 */
  private deleteAudit(operator: bigint | null): Record<string, string | null> {
    return updateAudit(this.clock.format(new Date()), operator);
  }

  /** 逻辑删除一条访问令牌（Java OAuth2AccessTokenMapper#deleteById，填充审计列），返回是否由本次删除。 */
  async deleteAccessTokenById(manager: EntityManager, scope: TenantScope, id: bigint, operator: bigint | null): Promise<boolean> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_ACCESS_TOKEN)
      .set({ deleted: 1, ...this.deleteAudit(operator) })
      .where('id = :id', { id: sqlValue(id) });
    return affectedRows(await notDeleted(applyTenant(query, scope)).execute()) > 0;
  }

  /** 这些管理员在租户内未删除的刷新令牌（按主键升序，不加锁）。 */
  async selectRefreshTokensByAdmins(manager: EntityManager, scope: TenantScope, userIds: readonly bigint[]): Promise<OAuth2RefreshToken[]> {
    const rows = await this.refreshQuery(manager, scope)
      .andWhere('r.user_id IN (:...userIds) AND r.user_type = :userType', { userIds: sqlValue(userIds), userType: UserType.ADMIN })
      .orderBy('r.id')
      .getRawMany<Row>();
    return rows.map((row) => toRefreshToken(row, this.clock));
  }

  /** 按主键加排他锁读取刷新令牌（当前读，被并发删除的行不再返回）。 */
  async selectRefreshTokensByIdsForUpdate(manager: EntityManager, scope: TenantScope, ids: readonly bigint[]): Promise<OAuth2RefreshToken[]> {
    const rows = await this.refreshQuery(manager, scope)
      .andWhere('r.id IN (:...ids)', { ids: sqlValue(ids) })
      .orderBy('r.id')
      .setLock('pessimistic_write')
      .getRawMany<Row>();
    return rows.map((row) => toRefreshToken(row, this.clock));
  }

  /** 这些管理员在租户内未删除的访问令牌（按主键升序）。 */
  async selectAccessTokensByAdmins(manager: EntityManager, scope: TenantScope, userIds: readonly bigint[]): Promise<OAuth2AccessToken[]> {
    const rows = await this.accessQuery(manager, scope)
      .andWhere('a.user_id IN (:...userIds) AND a.user_type = :userType', { userIds: sqlValue(userIds), userType: UserType.ADMIN })
      .orderBy('a.id')
      .getRawMany<Row>();
    return rows.map((row) => toAccessToken(row, this.clock));
  }

  /** 逻辑删除刷新令牌（按主键，Java OAuth2RefreshTokenMapper#deleteByIds，填充审计列）。 */
  async deleteRefreshTokensByIds(manager: EntityManager, scope: TenantScope, ids: readonly bigint[], operator: bigint | null): Promise<void> {
    const query = manager.createQueryBuilder().update(Tables.OAUTH2_REFRESH_TOKEN).where('id IN (:...ids)', { ids: sqlValue(ids) });
    await markDeleted(applyTenant(query, scope), this.deleteAudit(operator));
  }

  /** 逻辑删除一条刷新令牌（按主键，Java OAuth2RefreshTokenMapper#deleteById，填充审计列），返回是否由本次删除。 */
  async deleteRefreshTokenById(manager: EntityManager, scope: TenantScope, id: bigint, operator: bigint | null): Promise<boolean> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_REFRESH_TOKEN)
      .set({ deleted: 1, ...this.deleteAudit(operator) })
      .where('id = :id', { id: sqlValue(id) });
    return affectedRows(await notDeleted(applyTenant(query, scope)).execute()) > 0;
  }

  /**
   * 逻辑删除这些管理员的授权码（Java 先按用户查出主键再 OAuth2CodeMapper#deleteByIds，填充审计列；这里按同样的条件直接
   * 更新，结果相同）。OAuth2CodeDO 继承 BaseDO 而非 TenantBaseDO，多租户拦截器不加租户条件（授权码写入时 tenant_id
   * 恒为 0），这里同样不按租户过滤。
   */
  async deleteCodesByAdmins(manager: EntityManager, userIds: readonly bigint[], operator: bigint | null): Promise<void> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_CODE)
      .where('user_id IN (:...userIds) AND user_type = :userType', { userIds: sqlValue(userIds), userType: UserType.ADMIN });
    await markDeleted(query, this.deleteAudit(operator));
  }

  /**
   * 按令牌值逻辑删除刷新令牌（Java OAuth2RefreshTokenMapper#deleteByRefreshToken 是 delete(Wrapper)，不填充审计列，
   * update_time 由列的 ON UPDATE CURRENT_TIMESTAMP 更新），返回是否由本次删除。
   */
  async deleteRefreshToken(manager: EntityManager, scope: TenantScope, token: string): Promise<boolean> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_REFRESH_TOKEN)
      .set({ deleted: 1 })
      .where('refresh_token = :token', { token });
    return affectedRows(await notDeleted(applyTenant(query, scope)).execute()) > 0;
  }
}
