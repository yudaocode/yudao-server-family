/**
 * 定时任务与执行日志表访问（JobMapper、JobLogMapper）。infra_job、infra_job_log 的 JobDO、JobLogDO 标注 @TenantIgnore，
 * 表没有 tenant_id 列，所有租户共用。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { cleanBefore } from '../../framework/db/clean.js';
import {
  executeUpdate,
  type InsertKey,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, param, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { CONFIG_TABLE } from '../config/config.repository.js';
import { ConfigType } from '../enums/index.js';

export const JOB_TABLE = 'infra_job';
export const JOB_LOG_TABLE = 'infra_job_log';

export const JOB_COLUMNS = [
  'id',
  'name',
  'status',
  'handler_name',
  'handler_param',
  'cron_expression',
  'retry_count',
  'retry_interval',
  'monitor_timeout',
  'create_time',
];

export const JOB_LOG_COLUMNS = [
  'id',
  'job_id',
  'handler_name',
  'handler_param',
  'execute_index',
  'begin_time',
  'end_time',
  'duration',
  'status',
  'result',
  'create_time',
];

type Row = Record<string, unknown>;

/** JobDO。 */
export interface Job {
  id: bigint;
  name: string;
  status: number;
  handlerName: string;
  handlerParam: string | null;
  cronExpression: string;
  retryCount: number;
  retryInterval: number;
  monitorTimeout: number;
  createTime: Date;
}

/** JobLogDO。 */
export interface JobLog {
  id: bigint;
  jobId: bigint;
  handlerName: string;
  handlerParam: string | null;
  executeIndex: number;
  beginTime: Date;
  endTime: Date | null;
  duration: number | null;
  status: number;
  result: string | null;
  createTime: Date;
}

function toJob(row: Row, clock: ZoneClock): Job {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    status: toInt(row.status),
    handlerName: String(row.handler_name),
    handlerParam: toStringOrNull(row.handler_param),
    cronExpression: String(row.cron_expression),
    retryCount: toInt(row.retry_count),
    retryInterval: toInt(row.retry_interval),
    monitorTimeout: toInt(row.monitor_timeout),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toJobLog(row: Row, clock: ZoneClock): JobLog {
  return {
    id: toBigInt(row.id),
    jobId: toBigInt(row.job_id),
    handlerName: String(row.handler_name),
    handlerParam: toStringOrNull(row.handler_param),
    executeIndex: toInt(row.execute_index),
    beginTime: clock.parse(String(row.begin_time)),
    endTime: row.end_time === null || row.end_time === undefined ? null : clock.parse(String(row.end_time)),
    duration: row.duration === null || row.duration === undefined ? null : toInt(row.duration),
    status: toInt(row.status),
    result: toStringOrNull(row.result),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** JobPageReqVO。 */
export interface JobPageQuery {
  page: PageParam;
  name: string | null;
  status: number | null;
  handlerName: string | null;
}

/** JobLogPageReqVO（时间为本地时间文本）。 */
export interface JobLogPageQuery {
  page: PageParam;
  jobId: bigint | null;
  handlerName: string | null;
  beginTime: string | null;
  endTime: string | null;
  status: number | null;
}

/** 查询条件：按列筛选的任务。 */
export type JobFilter = (query: SelectQueryBuilder<ObjectLiteral>) => SelectQueryBuilder<ObjectLiteral>;

@Injectable()
export class JobRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(JOB_TABLE, 'j'), 'j');
  }

  private columns(): string[] {
    return JOB_COLUMNS.map((column) => `j.${column} AS ${column}`);
  }

  /**
   * 集群模式下串行化各实例的任务创建与修改：锁定首行系统内置配置（ConfigDO 忽略租户，系统配置不能删除或改类型），任务表
   * 为空时也能锁住，随事务结束释放（同 PHP JobRepository#lockJobWrites）。调用方用 READ COMMITTED，锁后另发语句查重。
   */
  async lockJobWrites(manager: EntityManager): Promise<void> {
    const row = await notDeleted(manager.createQueryBuilder().from(CONFIG_TABLE, 'c'), 'c')
      .andWhere('c.type = :type', { type: ConfigType.SYSTEM })
      .select('c.id', 'id')
      .orderBy('c.id')
      .limit(1)
      .setLock('pessimistic_write')
      .getRawOne<Row>();
    if (row === undefined) {
      throw new SystemError('缺少用于定时任务加锁的系统内置配置');
    }
  }

  /** 未删除的任务，按编号升序；filter 加筛选条件、limit 限制行数。 */
  async selectList(manager: EntityManager, clock: ZoneClock, filter?: JobFilter, limit?: number): Promise<Job[]> {
    let query = this.select(manager);
    if (filter) {
      query = filter(query);
    }
    query = query.select(this.columns()).orderBy('j.id');
    if (limit !== undefined) {
      query = query.limit(limit);
    }
    const rows = await query.getRawMany<Row>();
    return rows.map((row) => toJob(row, clock));
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<Job | null> {
    return (await this.selectList(manager, clock, byIds([id]), 1))[0] ?? null;
  }

  /** JobMapper#selectPage：名称、处理器名模糊匹配，状态精确匹配，按编号倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: JobPageQuery): Promise<PageResult<Job>> {
    return selectPage(
      () => {
        const query = eqIfPresent(likeIfPresent(this.select(manager), 'j.name', req.name), 'j.status', req.status);
        return likeIfPresent(query, 'j.handler_name', req.handlerName);
      },
      this.columns(),
      [['j.id', 'DESC']],
      req.page,
      (row) => toJob(row, clock),
    );
  }

  /** key 见 insertRow：发出 INSERT 前写入实际将用的主键，供写库结果不确定时重读。 */
  insert(manager: EntityManager, values: Record<string, unknown>, key?: InsertKey): Promise<bigint> {
    return insertRow(manager, JOB_TABLE, values, key);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(JOB_TABLE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(
      manager.createQueryBuilder().update(JOB_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }),
      audit,
    );
  }
}

/** 按编号筛选。 */
export function byIds(ids: readonly bigint[]): JobFilter {
  return (query) => {
    if (ids.length === 0) {
      return query.andWhere('1 = 0');
    }
    const name = param('ids');
    return query.andWhere(`j.id IN (:...${name})`, { [name]: sqlValue(ids) });
  };
}

@Injectable()
export class JobLogRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(JOB_LOG_TABLE, 'l'), 'l');
  }

  private columns(): string[] {
    return JOB_LOG_COLUMNS.map((column) => `l.${column} AS ${column}`);
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<JobLog | null> {
    const rows = await this.select(manager)
      .andWhere('l.id = :id', { id: sqlValue(id) })
      .select(this.columns())
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toJobLog(row, clock);
  }

  /**
   * JobLogMapper#selectPage：任务编号、状态精确匹配，处理器名模糊匹配，开始时间不早于 beginTime、结束时间不晚于 endTime，
   * 按编号倒序。
   */
  selectPage(manager: EntityManager, clock: ZoneClock, req: JobLogPageQuery): Promise<PageResult<JobLog>> {
    return selectPage(
      () => {
        let query = likeIfPresent(eqIfPresent(this.select(manager), 'l.job_id', req.jobId), 'l.handler_name', req.handlerName);
        if (req.beginTime !== null) {
          const name = param();
          query = query.andWhere(`l.begin_time >= :${name}`, { [name]: req.beginTime });
        }
        if (req.endTime !== null) {
          const name = param();
          query = query.andWhere(`l.end_time <= :${name}`, { [name]: req.endTime });
        }
        return eqIfPresent(query, 'l.status', req.status);
      },
      this.columns(),
      [['l.id', 'DESC']],
      req.page,
      (row) => toJobLog(row, clock),
    );
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, JOB_LOG_TABLE, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(JOB_LOG_TABLE)).andWhere('id = :id', {
      id: sqlValue(id),
    });
    return executeUpdate(query, values);
  }

  /** JobLogServiceImpl#cleanJobLog：物理删除创建时间早于 exceedDay 天前的日志，每批 deleteLimit 行。 */
  clean(manager: EntityManager, clock: ZoneClock, exceedDay: number, deleteLimit: number): Promise<number> {
    return cleanBefore(manager, clock, JOB_LOG_TABLE, 'create_time', exceedDay, deleteLimit);
  }
}
