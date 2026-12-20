/**
 * API 访问日志与 API 错误日志表访问（ApiAccessLogMapper、ApiErrorLogMapper）。两张表的实体没有 @TenantIgnore：查询与修改按租户。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  notDeleted,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';

export const API_ACCESS_LOG_TABLE = 'infra_api_access_log';
export const API_ERROR_LOG_TABLE = 'infra_api_error_log';

type Row = Record<string, unknown>;

/** ApiAccessLogDO。 */
export interface ApiAccessLog {
  id: bigint;
  traceId: string;
  userId: bigint;
  userType: number;
  applicationName: string;
  requestMethod: string;
  requestUrl: string;
  requestParams: string | null;
  responseBody: string | null;
  userIp: string;
  userAgent: string;
  operateModule: string | null;
  operateName: string | null;
  operateType: number | null;
  beginTime: Date;
  endTime: Date;
  duration: number;
  resultCode: number;
  resultMsg: string | null;
  createTime: Date;
}

/** ApiErrorLogDO。 */
export interface ApiErrorLog {
  id: bigint;
  traceId: string;
  userId: bigint;
  userType: number;
  applicationName: string;
  requestMethod: string;
  requestUrl: string;
  requestParams: string;
  userIp: string;
  userAgent: string;
  exceptionTime: Date;
  exceptionName: string;
  exceptionMessage: string;
  exceptionRootCauseMessage: string;
  exceptionStackTrace: string;
  exceptionClassName: string;
  exceptionFileName: string;
  exceptionMethodName: string;
  exceptionLineNumber: number;
  processStatus: number;
  processTime: Date | null;
  processUserId: bigint | null;
  createTime: Date;
}

const ACCESS_COLUMNS = [
  'id',
  'trace_id',
  'user_id',
  'user_type',
  'application_name',
  'request_method',
  'request_url',
  'request_params',
  'response_body',
  'user_ip',
  'user_agent',
  'operate_module',
  'operate_name',
  'operate_type',
  'begin_time',
  'end_time',
  'duration',
  'result_code',
  'result_msg',
  'create_time',
];

const ERROR_COLUMNS = [
  'id',
  'trace_id',
  'user_id',
  'user_type',
  'application_name',
  'request_method',
  'request_url',
  'request_params',
  'user_ip',
  'user_agent',
  'exception_time',
  'exception_name',
  'exception_message',
  'exception_root_cause_message',
  'exception_stack_trace',
  'exception_class_name',
  'exception_file_name',
  'exception_method_name',
  'exception_line_number',
  'process_status',
  'process_time',
  'process_user_id',
  'create_time',
];

/** 两张表的审计与租户列（启动时检查表结构用）。 */
export const API_LOG_BASE_COLUMNS = ['creator', 'create_time', 'updater', 'update_time', 'deleted', 'tenant_id'];
export const API_ACCESS_LOG_COLUMNS = ACCESS_COLUMNS;
export const API_ERROR_LOG_COLUMNS = ERROR_COLUMNS;

function text(value: unknown): string {
  return String(value ?? '');
}

function time(value: unknown, clock: ZoneClock): Date {
  return clock.parse(String(value));
}

function toAccessLog(row: Row, clock: ZoneClock): ApiAccessLog {
  return {
    id: toBigInt(row.id),
    traceId: text(row.trace_id),
    userId: toBigInt(row.user_id),
    userType: toInt(row.user_type),
    applicationName: text(row.application_name),
    requestMethod: text(row.request_method),
    requestUrl: text(row.request_url),
    requestParams: toStringOrNull(row.request_params),
    responseBody: toStringOrNull(row.response_body),
    userIp: text(row.user_ip),
    userAgent: text(row.user_agent),
    operateModule: toStringOrNull(row.operate_module),
    operateName: toStringOrNull(row.operate_name),
    operateType: row.operate_type === null || row.operate_type === undefined ? null : toInt(row.operate_type),
    beginTime: time(row.begin_time, clock),
    endTime: time(row.end_time, clock),
    duration: toInt(row.duration),
    resultCode: toInt(row.result_code),
    resultMsg: toStringOrNull(row.result_msg),
    createTime: time(row.create_time, clock),
  };
}

function toErrorLog(row: Row, clock: ZoneClock): ApiErrorLog {
  return {
    id: toBigInt(row.id),
    traceId: text(row.trace_id),
    userId: toBigInt(row.user_id),
    userType: toInt(row.user_type),
    applicationName: text(row.application_name),
    requestMethod: text(row.request_method),
    requestUrl: text(row.request_url),
    requestParams: text(row.request_params),
    userIp: text(row.user_ip),
    userAgent: text(row.user_agent),
    exceptionTime: time(row.exception_time, clock),
    exceptionName: text(row.exception_name),
    exceptionMessage: text(row.exception_message),
    exceptionRootCauseMessage: text(row.exception_root_cause_message),
    exceptionStackTrace: text(row.exception_stack_trace),
    exceptionClassName: text(row.exception_class_name),
    exceptionFileName: text(row.exception_file_name),
    exceptionMethodName: text(row.exception_method_name),
    exceptionLineNumber: toInt(row.exception_line_number),
    processStatus: toInt(row.process_status),
    processTime: row.process_time === null || row.process_time === undefined ? null : time(row.process_time, clock),
    processUserId: toBigIntOrNull(row.process_user_id),
    createTime: time(row.create_time, clock),
  };
}

function columns(names: readonly string[], alias: string): string[] {
  return names.map((column) => `${alias}.${column} AS ${column}`);
}

/** ApiAccessLogPageReqVO。 */
export interface ApiAccessLogPageQuery {
  page: PageParam;
  userId: bigint | null;
  userType: number | null;
  applicationName: string | null;
  requestUrl: string | null;
  beginTime: TimeRange;
  duration: number | null;
  resultCode: number | null;
}

/** ApiErrorLogPageReqVO。 */
export interface ApiErrorLogPageQuery {
  page: PageParam;
  userId: bigint | null;
  userType: number | null;
  applicationName: string | null;
  requestUrl: string | null;
  exceptionTime: TimeRange;
  processStatus: number | null;
}

@Injectable()
export class ApiLogRepository {
  private selectAccess(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(API_ACCESS_LOG_TABLE, 'l'), ts, 'l'), 'l');
  }

  private selectError(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(API_ERROR_LOG_TABLE, 'l'), ts, 'l'), 'l');
  }

  insertAccessLog(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, API_ACCESS_LOG_TABLE, values);
  }

  insertErrorLog(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, API_ERROR_LOG_TABLE, values);
  }

  async selectAccessLogById(manager: EntityManager, clock: ZoneClock, ts: TenantScope, id: bigint): Promise<ApiAccessLog | null> {
    const row = await this.selectAccess(manager, ts)
      .andWhere('l.id = :id', { id: sqlValue(id) })
      .select(columns(ACCESS_COLUMNS, 'l'))
      .limit(1)
      .getRawOne<Row>();
    return row === undefined || row === null ? null : toAccessLog(row, clock);
  }

  /** ApiAccessLogMapper#selectPage：user_id、user_type、application_name 相等，request_url 模糊，begin_time 区间，duration 不小于，result_code 相等；按 id 倒序。 */
  selectAccessLogPage(
    manager: EntityManager,
    clock: ZoneClock,
    ts: TenantScope,
    req: ApiAccessLogPageQuery,
  ): Promise<PageResult<ApiAccessLog>> {
    return selectPage(
      () => {
        let query = this.selectAccess(manager, ts);
        query = eqIfPresent(query, 'l.user_id', req.userId);
        query = eqIfPresent(query, 'l.user_type', req.userType);
        query = eqIfPresent(query, 'l.application_name', req.applicationName);
        query = likeIfPresent(query, 'l.request_url', req.requestUrl);
        query = betweenIfPresent(query, 'l.begin_time', req.beginTime);
        if (req.duration !== null) {
          query.andWhere('l.duration >= :duration', { duration: req.duration });
        }
        return eqIfPresent(query, 'l.result_code', req.resultCode);
      },
      columns(ACCESS_COLUMNS, 'l'),
      [['l.id', 'DESC']],
      req.page,
      (row) => toAccessLog(row, clock),
    );
  }

  async selectErrorLogById(manager: EntityManager, clock: ZoneClock, ts: TenantScope, id: bigint): Promise<ApiErrorLog | null> {
    const row = await this.selectError(manager, ts)
      .andWhere('l.id = :id', { id: sqlValue(id) })
      .select(columns(ERROR_COLUMNS, 'l'))
      .limit(1)
      .getRawOne<Row>();
    return row === undefined || row === null ? null : toErrorLog(row, clock);
  }

  /** ApiErrorLogMapper#selectPage：user_id、user_type、application_name 相等，request_url 模糊，exception_time 区间，process_status 相等；按 id 倒序。 */
  selectErrorLogPage(
    manager: EntityManager,
    clock: ZoneClock,
    ts: TenantScope,
    req: ApiErrorLogPageQuery,
  ): Promise<PageResult<ApiErrorLog>> {
    return selectPage(
      () => {
        let query = this.selectError(manager, ts);
        query = eqIfPresent(query, 'l.user_id', req.userId);
        query = eqIfPresent(query, 'l.user_type', req.userType);
        query = eqIfPresent(query, 'l.application_name', req.applicationName);
        query = likeIfPresent(query, 'l.request_url', req.requestUrl);
        query = betweenIfPresent(query, 'l.exception_time', req.exceptionTime);
        return eqIfPresent(query, 'l.process_status', req.processStatus);
      },
      columns(ERROR_COLUMNS, 'l'),
      [['l.id', 'DESC']],
      req.page,
      (row) => toErrorLog(row, clock),
    );
  }

  updateErrorLogById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(API_ERROR_LOG_TABLE), ts)).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }
}
