/**
 * OAuth2 授权码表访问（OAuth2CodeMapper）。
 *
 * OAuth2CodeDO 虽然只继承 BaseDO，但没有标 @TenantIgnore，TenantDatabaseInterceptor 照样加租户条件：授权码只在签发它的
 * 租户里查得到，插入写当前租户。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { affectedRows, auditColumns, insertRow, notDeleted, sqlValue, toBigInt, toInt, updateAudit } from '../../framework/db/columns.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** OAuth2CodeDO。scopes 是库里的 JSON 文本；state 列不为空，缺省为空串。 */
export interface OAuth2CodeRow {
  id: bigint;
  code: string;
  userId: bigint;
  userType: number;
  clientId: string;
  scopes: string | null;
  redirectUri: string | null;
  state: string;
  expiresTime: Date;
}

/** 新授权码。scopes 为已编码的 JSON 文本；redirectUri、state 为 null 时不写（MyBatis-Plus 跳过 null 字段，state 取列默认值空串）。 */
export interface OAuth2CodeInsert {
  code: string;
  userId: bigint;
  userType: number;
  clientId: string;
  scopes: string | null;
  redirectUri: string | null;
  state: string | null;
  expiresTime: Date;
}

const CODE_COLUMNS = ['id', 'user_id', 'user_type', 'code', 'client_id', 'scopes', 'expires_time', 'redirect_uri', 'state'];

@Injectable()
export class OAuth2CodeRepository {
  constructor(@Inject(ZoneClock) private readonly clock: ZoneClock) {}

  /** OAuth2CodeMapper#insert：填充 create_time、update_time、creator、updater（登录用户，匿名为 NULL）。 */
  insert(manager: EntityManager, scope: TenantScope, code: OAuth2CodeInsert, operator: bigint | null): Promise<bigint> {
    const now = this.clock.format(new Date());
    const values: Record<string, unknown> = {
      user_id: code.userId,
      user_type: code.userType,
      code: code.code,
      client_id: code.clientId,
      expires_time: this.clock.format(code.expiresTime),
      create_time: now,
      update_time: now,
      tenant_id: scope.insertId(),
      ...auditColumns(operator),
    };
    if (code.scopes !== null) {
      values.scopes = code.scopes;
    }
    if (code.redirectUri !== null) {
      values.redirect_uri = code.redirectUri;
    }
    if (code.state !== null) {
      values.state = code.state;
    }
    return insertRow(manager, Tables.OAUTH2_CODE, values);
  }

  /**
   * OAuth2CodeMapper#selectByCode（`selectOne`：多行时 MyBatis 抛 TooManyResultsException，按系统异常）。lock 为 true 时在调用方的
   * 事务里加排他锁，并发使用同一授权码的请求在这里排队。
   */
  async selectByCode(manager: EntityManager, scope: TenantScope, code: string, lock: boolean): Promise<OAuth2CodeRow | null> {
    let query = notDeleted(manager.createQueryBuilder().select(selectColumns('c', CODE_COLUMNS)).from(Tables.OAUTH2_CODE, 'c'), 'c')
      .andWhere('c.code = :code', { code })
      .orderBy('c.id', 'ASC')
      .limit(2);
    if (lock) {
      query = query.setLock('pessimistic_write');
    }
    const rows = await applyTenant(query, scope, 'c').getRawMany<Row>();
    if (rows.length > 1) {
      throw new SystemError(`授权码 ${code} 查到多行（selectOne 要求至多一行）`);
    }
    const row = rows[0];
    if (row === undefined) {
      return null;
    }
    return {
      id: toBigInt(row.id),
      code: String(row.code),
      userId: toBigInt(row.user_id),
      userType: toInt(row.user_type),
      clientId: String(row.client_id),
      scopes: row.scopes === null || row.scopes === undefined ? null : String(row.scopes),
      redirectUri: row.redirect_uri === null || row.redirect_uri === undefined ? null : String(row.redirect_uri),
      state: row.state === null || row.state === undefined ? '' : String(row.state),
      expiresTime: this.clock.parse(String(row.expires_time)),
    };
  }

  /** OAuth2CodeMapper#deleteById：逻辑删除并填充 update_time、updater；返回是否由本次删除。 */
  async deleteById(manager: EntityManager, scope: TenantScope, id: bigint, operator: bigint | null): Promise<boolean> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.OAUTH2_CODE))
      .set({ deleted: 1, ...updateAudit(this.clock.format(new Date()), operator) })
      .andWhere('id = :id', { id: sqlValue(id) });
    return affectedRows(await applyTenant(query, scope).execute()) > 0;
  }
}
