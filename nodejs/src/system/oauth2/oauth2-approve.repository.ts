/**
 * OAuth2 批准表访问（OAuth2ApproveMapper）。
 *
 * OAuth2ApproveDO 虽然只继承 BaseDO，但没有标 @TenantIgnore，TenantDatabaseInterceptor 照样加租户条件：查询、更新限定在
 * 当前租户，插入写当前租户。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import {
  auditColumns,
  bitToBoolean,
  executeUpdate,
  insertRow,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  updateAudit,
} from '../../framework/db/columns.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** OAuth2ApproveDO。 */
export interface OAuth2ApproveRow {
  id: bigint;
  userId: bigint;
  userType: number;
  clientId: string;
  scope: string;
  approved: boolean;
  expiresTime: Date;
}

/** 保存批准时的字段（OAuth2ApproveDO 的非 null 字段）。 */
export interface OAuth2ApproveSave {
  userId: bigint;
  userType: number;
  clientId: string;
  scope: string;
  approved: boolean;
  expiresTime: Date;
}

const APPROVE_COLUMNS = ['id', 'user_id', 'user_type', 'client_id', 'scope', 'approved', 'expires_time'];

@Injectable()
export class OAuth2ApproveRepository {
  constructor(@Inject(ZoneClock) private readonly clock: ZoneClock) {}

  /** OAuth2ApproveMapper#selectListByUserIdAndUserTypeAndClientId（按主键升序，Java 没有排序，InnoDB 按索引与主键的顺序返回）。 */
  async selectList(
    manager: EntityManager,
    scope: TenantScope,
    userId: bigint,
    userType: number,
    clientId: string,
  ): Promise<OAuth2ApproveRow[]> {
    const query = manager.createQueryBuilder().select(selectColumns('a', APPROVE_COLUMNS)).from(Tables.OAUTH2_APPROVE, 'a');
    const rows = await notDeleted(applyTenant(query, scope, 'a'), 'a')
      .andWhere('a.user_id = :userId AND a.user_type = :userType AND a.client_id = :clientId', {
        userId: sqlValue(userId),
        userType,
        clientId,
      })
      .orderBy('a.id', 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => ({
      id: toBigInt(row.id),
      userId: toBigInt(row.user_id),
      userType: toInt(row.user_type),
      clientId: String(row.client_id),
      scope: String(row.scope),
      approved: bitToBoolean(row.approved),
      expiresTime: this.clock.parse(String(row.expires_time)),
    }));
  }

  /**
   * OAuth2ApproveMapper#update(updateObj)：`update(entity, wrapper)`，条件为 user_id、user_type、client_id、scope 相等
   * （加逻辑删除条件），SET 写实体的全部非 null 字段，另填充 update_time、updater（匿名为 NULL）；返回影响的行数。
   */
  update(manager: EntityManager, scope: TenantScope, save: OAuth2ApproveSave, operator: bigint | null): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.OAUTH2_APPROVE)).andWhere(
      'user_id = :userId AND user_type = :userType AND client_id = :clientId AND scope = :scope',
      { userId: sqlValue(save.userId), userType: save.userType, clientId: save.clientId, scope: save.scope },
    );
    return executeUpdate(applyTenant(query, scope), {
      user_id: save.userId,
      user_type: save.userType,
      client_id: save.clientId,
      scope: save.scope,
      approved: save.approved,
      expires_time: this.clock.format(save.expiresTime),
      ...updateAudit(this.clock.format(new Date()), operator),
    });
  }

  /** OAuth2ApproveMapper#insert：填充 create_time、update_time、creator、updater。 */
  insert(manager: EntityManager, scope: TenantScope, save: OAuth2ApproveSave, operator: bigint | null): Promise<bigint> {
    const now = this.clock.format(new Date());
    return insertRow(manager, Tables.OAUTH2_APPROVE, {
      user_id: save.userId,
      user_type: save.userType,
      client_id: save.clientId,
      scope: save.scope,
      approved: save.approved,
      expires_time: this.clock.format(save.expiresTime),
      create_time: now,
      update_time: now,
      tenant_id: scope.insertId(),
      ...auditColumns(operator),
    });
  }
}
