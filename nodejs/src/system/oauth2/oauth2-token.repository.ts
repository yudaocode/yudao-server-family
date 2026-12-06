/**
 * 访问令牌与刷新令牌表的访问（OAuth2AccessTokenMapper、OAuth2RefreshTokenMapper）。两张表都带 tenant_id。
 *
 * 按令牌值全局识别时用 GLOBAL_LOOKUP，依据是 Java OAuth2AccessTokenMapper#selectByAccessToken、
 * OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore（上传文件等请求可能不带 tenant-id，令牌值本身
 * 全局唯一）。刷新、登出只在令牌所属租户内进行，见 oauth2-token.service.ts。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { affectedRows, auditColumns, insertRow, notDeleted, sqlValue } from '../../framework/db/columns.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, TenantScope } from '../../framework/tenant/tenant-scope.js';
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

  /** 逻辑删除一条访问令牌，返回是否由本次删除。 */
  async deleteAccessTokenById(manager: EntityManager, scope: TenantScope, id: bigint): Promise<boolean> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_ACCESS_TOKEN)
      .set({ deleted: true })
      .where('id = :id', { id: sqlValue(id) });
    return affectedRows(await notDeleted(applyTenant(query, scope)).execute()) > 0;
  }

  /** 逻辑删除刷新令牌，返回是否由本次删除。 */
  async deleteRefreshToken(manager: EntityManager, scope: TenantScope, token: string): Promise<boolean> {
    const query = manager
      .createQueryBuilder()
      .update(Tables.OAUTH2_REFRESH_TOKEN)
      .set({ deleted: true })
      .where('refresh_token = :token', { token });
    return affectedRows(await notDeleted(applyTenant(query, scope)).execute()) > 0;
  }
}
