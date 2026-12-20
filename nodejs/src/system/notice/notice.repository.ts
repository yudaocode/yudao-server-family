/**
 * 通知公告表访问（NoticeMapper）。system_notice 继承 BaseDO（没有 @TenantIgnore），按租户隔离。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, sqlValue, toBigInt, toInt } from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** NoticeDO（含 BaseDO 的审计字段，公告推送按 NoticeDO 整体序列化）。 */
export interface Notice {
  id: bigint;
  title: string;
  type: number;
  content: string;
  status: number;
  createTime: Date;
  updateTime: Date;
  creator: string | null;
  updater: string | null;
}

const NOTICE_COLUMNS = ['id', 'title', 'type', 'content', 'status', 'create_time', 'update_time', 'creator', 'updater'];

function toNotice(row: Row, clock: ZoneClock): Notice {
  return {
    id: toBigInt(row.id),
    title: String(row.title),
    type: toInt(row.type),
    content: String(row.content),
    status: toInt(row.status),
    createTime: clock.parse(String(row.create_time)),
    updateTime: clock.parse(String(row.update_time)),
    creator: row.creator === null || row.creator === undefined ? null : String(row.creator),
    updater: row.updater === null || row.updater === undefined ? null : String(row.updater),
  };
}

/** NoticePageReqVO。 */
export interface NoticePageQuery {
  page: PageParam;
  title: string | null;
  status: number | null;
}

@Injectable()
export class NoticeRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.NOTICE, 'n'), ts, 'n'), 'n');
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Notice | null> {
    const rows = await this.select(manager, ts)
      .select(selectColumns('n', NOTICE_COLUMNS))
      .andWhere('n.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toNotice(row, clock);
  }

  /** NoticeMapper#selectPage：title 模糊，status 相等，按 id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: NoticePageQuery): Promise<PageResult<Notice>> {
    return selectPage(
      () => eqIfPresent(likeIfPresent(this.select(manager, ts), 'n.title', req.title), 'n.status', req.status),
      selectColumns('n', NOTICE_COLUMNS),
      [['n.id', 'DESC']],
      req.page,
      (row) => toNotice(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.NOTICE, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.NOTICE), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(Tables.NOTICE), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }
}
