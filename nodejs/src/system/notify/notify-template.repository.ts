/**
 * 站内信模板表访问（NotifyTemplateMapper）。NotifyTemplateDO 标注 @TenantIgnore，所有租户共用，表里没有 tenant_id 列。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, sqlValue, toBigInt, toInt, toStringOrNull } from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage, whereIn } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';
import { NOTIFY_TEMPLATE_SCOPE } from './notify.schema.js';

type Row = Record<string, unknown>;

/** NotifyTemplateDO。params 是库里的 JSON 文本。 */
export interface NotifyTemplate {
  id: bigint;
  name: string;
  code: string;
  type: number;
  nickname: string;
  content: string;
  params: string | null;
  status: number;
  remark: string | null;
  createTime: Date;
}

const TEMPLATE_COLUMNS = ['id', 'name', 'code', 'type', 'nickname', 'content', 'params', 'status', 'remark', 'create_time'];

function toTemplate(row: Row, clock: ZoneClock): NotifyTemplate {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    code: String(row.code),
    type: toInt(row.type),
    nickname: String(row.nickname),
    content: String(row.content),
    params: toStringOrNull(row.params),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** NotifyTemplatePageReqVO。 */
export interface NotifyTemplatePageQuery {
  page: PageParam;
  code: string | null;
  name: string | null;
  status: number | null;
  createTime: TimeRange;
}

@Injectable()
export class NotifyTemplateRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.NOTIFY_TEMPLATE, 't'), NOTIFY_TEMPLATE_SCOPE, 't'), 't');
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<NotifyTemplate | null> {
    const rows = await this.select(manager)
      .select(selectColumns('t', TEMPLATE_COLUMNS))
      .andWhere('t.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toTemplate(row, clock);
  }

  /** 按编码取最多 limit 行（按主键升序）：selectByCode 是 selectOne，调用方用 2 判断是否多于一行。 */
  async selectByCode(manager: EntityManager, clock: ZoneClock, code: string, limit: number): Promise<NotifyTemplate[]> {
    const rows = await this.select(manager)
      .select(selectColumns('t', TEMPLATE_COLUMNS))
      .andWhere('t.code = :code', { code })
      .orderBy('t.id', 'ASC')
      .limit(limit)
      .getRawMany<Row>();
    return rows.map((row) => toTemplate(row, clock));
  }

  /** NotifyTemplateMapper#selectPage：code、name 模糊，status 相等，创建时间区间，按 id 倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: NotifyTemplatePageQuery): Promise<PageResult<NotifyTemplate>> {
    return selectPage(
      () => {
        const query = likeIfPresent(this.select(manager), 't.code', req.code);
        likeIfPresent(query, 't.name', req.name);
        eqIfPresent(query, 't.status', req.status);
        return betweenIfPresent(query, 't.create_time', req.createTime);
      },
      selectColumns('t', TEMPLATE_COLUMNS),
      [['t.id', 'DESC']],
      req.page,
      (row) => toTemplate(row, clock),
    );
  }

  /** NotifyTemplateMapper#selectListByStatus（按主键顺序）。 */
  async selectListByStatus(manager: EntityManager, clock: ZoneClock, status: number): Promise<NotifyTemplate[]> {
    const rows = await eqIfPresent(this.select(manager), 't.status', status)
      .select(selectColumns('t', TEMPLATE_COLUMNS))
      .orderBy('t.id', 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toTemplate(row, clock));
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.NOTIFY_TEMPLATE, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.NOTIFY_TEMPLATE), NOTIFY_TEMPLATE_SCOPE)).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = whereIn(applyTenant(manager.createQueryBuilder().update(Tables.NOTIFY_TEMPLATE), NOTIFY_TEMPLATE_SCOPE), 'id', ids);
    return markDeleted(query, audit);
  }
}
