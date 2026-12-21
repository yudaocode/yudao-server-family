/**
 * OAuth2 批准表访问（OAuth2ApproveMapper）。
 *
 * OAuth2ApproveDO 继承 BaseDO 而不是 TenantBaseDO，TenantDatabaseInterceptor 自动忽略这张表：查询不加租户条件，
 * 插入不写 tenant_id（列默认值 0），所以这里的方法不接收租户作用域。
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
import { selectColumns } from '../entity/tables.js';

/** 表名；`system_oauth2_approve_seq` 由 insertRow 按「表名_seq」推出。接线后可改用 Tables.OAUTH2_APPROVE。 */
export const OAUTH2_APPROVE_TABLE = 'system_oauth2_approve';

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
  async selectList(manager: EntityManager, userId: bigint, userType: number, clientId: string): Promise<OAuth2ApproveRow[]> {
    const rows = await notDeleted(manager.createQueryBuilder().select(selectColumns('a', APPROVE_COLUMNS)).from(OAUTH2_APPROVE_TABLE, 'a'), 'a')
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
  update(manager: EntityManager, save: OAuth2ApproveSave, operator: bigint | null): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(OAUTH2_APPROVE_TABLE)).andWhere(
      'user_id = :userId AND user_type = :userType AND client_id = :clientId AND scope = :scope',
      { userId: sqlValue(save.userId), userType: save.userType, clientId: save.clientId, scope: save.scope },
    );
    return executeUpdate(query, {
      user_id: save.userId,
      user_type: save.userType,
      client_id: save.clientId,
      scope: save.scope,
      approved: save.approved,
      expires_time: this.clock.format(save.expiresTime),
      ...updateAudit(this.clock.format(new Date()), operator),
    });
  }

  /** OAuth2ApproveMapper#insert：填充 create_time、update_time、creator、updater；tenant_id 取列默认值。 */
  insert(manager: EntityManager, save: OAuth2ApproveSave, operator: bigint | null): Promise<bigint> {
    const now = this.clock.format(new Date());
    return insertRow(manager, OAUTH2_APPROVE_TABLE, {
      user_id: save.userId,
      user_type: save.userType,
      client_id: save.clientId,
      scope: save.scope,
      approved: save.approved,
      expires_time: this.clock.format(save.expiresTime),
      create_time: now,
      update_time: now,
      ...auditColumns(operator),
    });
  }
}
