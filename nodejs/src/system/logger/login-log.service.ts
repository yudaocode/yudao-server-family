/**
 * 登录日志（LoginLogServiceImpl）：写入、分页与详情。写入立即落库：登录流程不在事务里，后续失败也保留日志，与 Java 一致。
 * trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type ObjectLiteral, type SelectQueryBuilder } from 'typeorm';

import { auditColumns, insertRow, notDeleted, sqlValue, toBigInt, toInt } from '../../framework/db/columns.js';
import { betweenIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';
import { LoginResult } from '../enums/index.js';

type Row = Record<string, unknown>;

const COLUMNS = ['id', 'log_type', 'user_id', 'user_type', 'trace_id', 'username', 'result', 'user_ip', 'user_agent', 'create_time'];

/** LoginLogRespVO（字段顺序同 Java）。 */
export interface LoginLogRespVO {
  id: bigint;
  logType: number;
  userId: bigint;
  userType: number;
  traceId: string;
  username: string;
  result: number;
  userIp: string;
  userAgent: string;
  createTime: Date;
}

/** LoginLogPageReqVO。 */
export interface LoginLogPageQuery {
  page: PageParam;
  userIp: string | null;
  username: string | null;
  status: boolean | null;
  createTime: TimeRange;
}

/** LoginLogCreateReqDTO；operator 为本次请求的登录用户（写 creator、updater），匿名为 null。 */
export interface LoginLogCreateReq {
  logType: number;
  userId: bigint | null;
  userType: number;
  username: string;
  result: number;
  userIp: string;
  userAgent: string;
  operator: bigint | null;
}

/** 按字符（码点）截断到列宽，避免超长的账号或 User-Agent 让日志写入失败。 */
export function truncateChars(value: string, limit: number): string {
  const chars = Array.from(value);
  return chars.length <= limit ? value : chars.slice(0, limit).join('');
}

@Injectable()
export class LoginLogService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private query(scope: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    const query = this.dataSource.manager.createQueryBuilder().from(Tables.LOGIN_LOG, 'l');
    return notDeleted(applyTenant(query, scope, 'l'), 'l');
  }

  private toResp(row: Row): LoginLogRespVO {
    return {
      id: toBigInt(row.id),
      logType: toInt(row.log_type),
      userId: toBigInt(row.user_id),
      userType: toInt(row.user_type),
      traceId: String(row.trace_id),
      username: String(row.username),
      result: toInt(row.result),
      userIp: String(row.user_ip),
      userAgent: String(row.user_agent),
      createTime: this.clock.parse(String(row.create_time)),
    };
  }

  /** LoginLogServiceImpl#getLoginLog。 */
  async getLoginLog(scope: TenantScope, id: bigint): Promise<LoginLogRespVO | null> {
    const row = await this.query(scope)
      .select(selectColumns('l', COLUMNS))
      .andWhere('l.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : this.toResp(row);
  }

  /** LoginLogMapper#selectPage：user_ip、username 模糊，create_time 区间；status 为 true 只看成功、false 只看失败；id 倒序。 */
  getLoginLogPage(scope: TenantScope, req: LoginLogPageQuery): Promise<PageResult<LoginLogRespVO>> {
    return selectPage(
      () => {
        let query = likeIfPresent(likeIfPresent(this.query(scope), 'l.user_ip', req.userIp), 'l.username', req.username);
        query = betweenIfPresent(query, 'l.create_time', req.createTime);
        if (req.status === true) {
          query = query.andWhere('l.result = :success', { success: LoginResult.SUCCESS });
        } else if (req.status === false) {
          query = query.andWhere('l.result > :success', { success: LoginResult.SUCCESS });
        }
        return query;
      },
      selectColumns('l', COLUMNS),
      [['l.id', 'DESC']],
      req.page,
      (row) => this.toResp(row),
    );
  }

  async createLoginLog(scope: TenantScope, req: LoginLogCreateReq): Promise<void> {
    const tenantId = scope.insertId();
    const now = this.clock.format(new Date());
    await insertRow(this.dataSource.manager, Tables.LOGIN_LOG, {
      log_type: req.logType,
      trace_id: '',
      user_id: req.userId ?? 0n,
      user_type: req.userType,
      username: truncateChars(req.username, 50),
      result: req.result,
      user_ip: truncateChars(req.userIp, 50),
      user_agent: truncateChars(req.userAgent, 512),
      create_time: now,
      update_time: now,
      ...auditColumns(req.operator),
      tenant_id: tenantId,
    });
  }
}
