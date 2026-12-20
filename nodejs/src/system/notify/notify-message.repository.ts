/**
 * 站内信表访问（NotifyMessageMapper）。system_notify_message 继承 BaseDO（带 tenant_id），按租户隔离。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { bitToBoolean, executeUpdate, insertRow, notDeleted, toBigInt, toInt, toStringOrNull } from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectCount, selectPage, whereEq, whereIn } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** NotifyMessageDO。templateParams 是库里的 JSON 文本。 */
export interface NotifyMessage {
  id: bigint;
  userId: bigint;
  userType: number;
  templateId: bigint;
  templateCode: string;
  templateNickname: string;
  templateContent: string;
  templateType: number;
  templateParams: string | null;
  readStatus: boolean;
  readTime: Date | null;
  createTime: Date;
}

const MESSAGE_COLUMNS = [
  'id',
  'user_id',
  'user_type',
  'template_id',
  'template_code',
  'template_nickname',
  'template_content',
  'template_type',
  'template_params',
  'read_status',
  'read_time',
  'create_time',
];

function toMessage(row: Row, clock: ZoneClock): NotifyMessage {
  const readTime = toStringOrNull(row.read_time);
  return {
    id: toBigInt(row.id),
    userId: toBigInt(row.user_id),
    userType: toInt(row.user_type),
    templateId: toBigInt(row.template_id),
    templateCode: String(row.template_code),
    templateNickname: String(row.template_nickname),
    templateContent: String(row.template_content),
    templateType: toInt(row.template_type),
    templateParams: toStringOrNull(row.template_params),
    readStatus: bitToBoolean(row.read_status),
    readTime: readTime === null ? null : clock.parse(readTime),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** NotifyMessagePageReqVO。 */
export interface NotifyMessagePageQuery {
  page: PageParam;
  userId: bigint | null;
  userType: number | null;
  templateCode: string | null;
  templateType: number | null;
  createTime: TimeRange;
}

/** NotifyMessageMyPageReqVO。 */
export interface NotifyMessageMyPageQuery {
  page: PageParam;
  readStatus: boolean | null;
  createTime: TimeRange;
}

@Injectable()
export class NotifyMessageRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.NOTIFY_MESSAGE, 'm'), ts, 'm'), 'm');
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<NotifyMessage | null> {
    const rows = await whereEq(this.select(manager, ts), 'm.id', id).select(selectColumns('m', MESSAGE_COLUMNS)).limit(1).getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toMessage(row, clock);
  }

  /** NotifyMessageMapper#selectPage(NotifyMessagePageReqVO)。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: NotifyMessagePageQuery): Promise<PageResult<NotifyMessage>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, ts), 'm.user_id', req.userId);
        eqIfPresent(query, 'm.user_type', req.userType);
        likeIfPresent(query, 'm.template_code', req.templateCode);
        eqIfPresent(query, 'm.template_type', req.templateType);
        return betweenIfPresent(query, 'm.create_time', req.createTime);
      },
      selectColumns('m', MESSAGE_COLUMNS),
      [['m.id', 'DESC']],
      req.page,
      (row) => toMessage(row, clock),
    );
  }

  /** NotifyMessageMapper#selectPage(NotifyMessageMyPageReqVO, userId, userType)。 */
  selectMyPage(
    manager: EntityManager,
    ts: TenantScope,
    clock: ZoneClock,
    req: NotifyMessageMyPageQuery,
    userId: bigint,
    userType: number,
  ): Promise<PageResult<NotifyMessage>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, ts), 'm.read_status', req.readStatus === null ? null : req.readStatus ? 1 : 0);
        betweenIfPresent(query, 'm.create_time', req.createTime);
        whereEq(query, 'm.user_id', userId);
        return whereEq(query, 'm.user_type', userType);
      },
      selectColumns('m', MESSAGE_COLUMNS),
      [['m.id', 'DESC']],
      req.page,
      (row) => toMessage(row, clock),
    );
  }

  /** NotifyMessageMapper#selectUnreadListByUserIdAndUserType：size 已由调用方校验为正数。 */
  async selectUnreadList(
    manager: EntityManager,
    ts: TenantScope,
    clock: ZoneClock,
    userId: bigint,
    userType: number,
    size: number,
  ): Promise<NotifyMessage[]> {
    const query = this.select(manager, ts);
    whereEq(query, 'm.user_id', userId);
    whereEq(query, 'm.user_type', userType);
    whereEq(query, 'm.read_status', 0);
    const rows = await query.select(selectColumns('m', MESSAGE_COLUMNS)).orderBy('m.id', 'DESC').limit(size).getRawMany<Row>();
    return rows.map((row) => toMessage(row, clock));
  }

  /** NotifyMessageMapper#selectUnreadCountByUserIdAndUserType。 */
  selectUnreadCount(manager: EntityManager, ts: TenantScope, userId: bigint, userType: number): Promise<bigint> {
    const query = this.select(manager, ts);
    whereEq(query, 'm.read_status', 0);
    whereEq(query, 'm.user_id', userId);
    whereEq(query, 'm.user_type', userType);
    return selectCount(query);
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.NOTIFY_MESSAGE, { ...values, tenant_id: ts.insertId() });
  }

  /**
   * NotifyMessageMapper#updateListRead：只改当前用户未读的消息。ids 为 null 时不限编号（标记全部已读）；
   * null 成员已由调用方去掉（`IN (NULL)` 匹配不到行）。
   */
  updateRead(
    manager: EntityManager,
    ts: TenantScope,
    ids: readonly bigint[] | null,
    userId: bigint,
    userType: number,
    values: Record<string, unknown>,
  ): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.NOTIFY_MESSAGE), ts));
    if (ids !== null) {
      whereIn(query, 'id', ids);
    }
    whereEq(query, 'user_id', userId);
    whereEq(query, 'user_type', userType);
    whereEq(query, 'read_status', 0);
    return executeUpdate(query, values);
  }
}
