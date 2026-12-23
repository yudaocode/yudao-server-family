/**
 * 操作日志：写入（framework/operatelog 的 OperateLogWriter）、分页与详情，对应 Java OperateLogServiceImpl。
 *
 * 与 Java 的差异（与 Go 相同）：Java 由 mzt-biz-log 在方法返回后异步写入，这里由最外层 service 在事务提交成功后同步
 * 写入（失败只记日志）；分页的 userName 按 easy-trans 的做法按租户查用户昵称、不套数据权限。
 */
import { Inject, Injectable } from '@nestjs/common';
import type { ObjectLiteral, SelectQueryBuilder } from 'typeorm';
import { DataSource } from 'typeorm';

import { insertAudit, insertRow, notDeleted, sqlValue, toBigInt, toInt, toStringOrNull } from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { OperateLogRecord, OperateLogRequest, OperateLogWriter } from '../../framework/operatelog/operate-log.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** OperateLogRespVO（字段顺序同 Java）。 */
export interface OperateLogRespVO {
  id: bigint;
  traceId: string;
  userId: bigint;
  userName: string | null;
  userType: number;
  type: string;
  subType: string;
  bizId: bigint;
  action: string;
  extra: string;
  requestMethod: string | null;
  requestUrl: string | null;
  userIp: string | null;
  userAgent: string | null;
  createTime: Date;
}

const COLUMNS = [
  'id',
  'trace_id',
  'user_id',
  'user_type',
  'type',
  'sub_type',
  'biz_id',
  'action',
  'extra',
  'request_method',
  'request_url',
  'user_ip',
  'user_agent',
  'create_time',
];

/** OperateLogPageReqVO。 */
export interface OperateLogPageQuery {
  page: PageParam;
  userId: bigint | null;
  bizId: bigint | null;
  type: string | null;
  subType: string | null;
  action: string | null;
  createTime: TimeRange;
}

/** 按字符（码点）截断到列宽，用于提交后写入的操作日志。 */
function truncateChars(value: string, limit: number): string {
  const chars = Array.from(value);
  return chars.length <= limit ? value : chars.slice(0, limit).join('');
}

@Injectable()
export class OperateLogService implements OperateLogWriter {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  /**
   * OperateLogServiceImpl#createOperateLog：trace_id 为空串（未接入链路追踪）；creator、updater 写操作人（登录用户随
   * TtlRunnable 传到 Java 的异步线程，由 DefaultDBFieldHandler 填充）。
   */
  async createOperateLogs(tenantId: bigint, request: OperateLogRequest, records: readonly OperateLogRecord[]): Promise<void> {
    const now = this.clock.format(new Date());
    for (const record of records) {
      await insertRow(this.dataSource.manager, Tables.OPERATE_LOG, {
        user_id: request.userId ?? 0n,
        user_type: request.userType,
        type: record.type,
        sub_type: record.subType,
        biz_id: record.bizId,
        action: truncateChars(record.action, 2000),
        extra: truncateChars(record.extra ?? '', 2000),
        request_method: request.method,
        request_url: truncateChars(request.url, 255),
        user_ip: truncateChars(request.userIp, 50),
        user_agent: truncateChars(request.userAgent, 512),
        ...insertAudit(now, request.userId),
        tenant_id: tenantId,
      });
    }
  }

  private query(scope: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    const query = this.dataSource.manager.createQueryBuilder().from(Tables.OPERATE_LOG, 'o');
    return notDeleted(applyTenant(query, scope, 'o'), 'o');
  }

  private toResp(row: Row): OperateLogRespVO {
    return {
      id: toBigInt(row.id),
      traceId: String(row.trace_id),
      userId: toBigInt(row.user_id),
      userName: null,
      userType: toInt(row.user_type),
      type: String(row.type),
      subType: String(row.sub_type),
      bizId: toBigInt(row.biz_id),
      action: String(row.action),
      extra: String(row.extra),
      requestMethod: toStringOrNull(row.request_method),
      requestUrl: toStringOrNull(row.request_url),
      userIp: toStringOrNull(row.user_ip),
      userAgent: toStringOrNull(row.user_agent),
      createTime: this.clock.parse(String(row.create_time)),
    };
  }

  /** OperateLogServiceImpl#getOperateLog（Controller 没有 @TransMethodResult，userName 为 null）。 */
  async getOperateLog(scope: TenantScope, id: bigint): Promise<OperateLogRespVO | null> {
    const row = await this.query(scope)
      .select(selectColumns('o', COLUMNS))
      .andWhere('o.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : this.toResp(row);
  }

  /** OperateLogMapper#selectPage：按 id 倒序，@TransMethodResult 按租户填 userName。 */
  async getOperateLogPage(scope: TenantScope, req: OperateLogPageQuery): Promise<PageResult<OperateLogRespVO>> {
    const page = await selectPage(
      () => {
        let query = eqIfPresent(eqIfPresent(this.query(scope), 'o.user_id', req.userId), 'o.biz_id', req.bizId);
        query = likeIfPresent(likeIfPresent(likeIfPresent(query, 'o.type', req.type), 'o.sub_type', req.subType), 'o.action', req.action);
        return betweenIfPresent(query, 'o.create_time', req.createTime);
      },
      selectColumns('o', COLUMNS),
      [['o.id', 'DESC']],
      req.page,
      (row) => this.toResp(row),
    );
    const ids = [...new Set(page.list.map((item) => item.userId))];
    if (ids.length > 0) {
      const users = notDeleted(applyTenant(this.dataSource.manager.createQueryBuilder().from(Tables.USERS, 'u'), scope, 'u'), 'u');
      const rows = await users
        .select(['u.id AS id', 'u.nickname AS nickname'])
        .andWhere('u.id IN (:...ids)', { ids: sqlValue(ids) })
        .getRawMany<Row>();
      const names = new Map(rows.map((row) => [toBigInt(row.id), String(row.nickname)]));
      for (const item of page.list) {
        item.userName = names.get(item.userId) ?? null;
      }
    }
    return page;
  }
}
