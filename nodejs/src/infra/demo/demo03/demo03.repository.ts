/**
 * 学生、学生课程、学生班级表访问（Demo03Student*Mapper、Demo03Course*Mapper、Demo03Grade*Mapper）。
 *
 * normal、erp、inner 三套 Mapper 在 Java 基线里的 SQL 相同（erp 另有子表分页），这里共用一份。三张表都带 tenant_id，
 * 按租户隔离。课程、班级的 DO 直接作为响应返回（含 BaseDO 的审计列与 deleted）。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import type { PageParam } from '../../../framework/common/pojo/page-param.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import {
  bitToBoolean,
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage, whereIn } from '../../../framework/db/where.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../../framework/web/binding/request-params.js';
import { demoColumns, DemoTables } from '../demo.common.js';

type Row = Record<string, unknown>;

/** Demo03StudentDO（响应只用其中的 RespVO 字段）。 */
export interface Demo03Student {
  id: bigint;
  name: string;
  sex: number;
  birthday: Date;
  description: string;
  createTime: Date;
}

/** BaseDO 的审计列与逻辑删除标志（课程、班级的 DO 原样返回）。 */
export interface BaseDoFields {
  createTime: Date;
  updateTime: Date;
  creator: string | null;
  updater: string | null;
  deleted: boolean;
}

/** Demo03CourseDO。 */
export interface Demo03Course extends BaseDoFields {
  id: bigint;
  studentId: bigint;
  name: string;
  score: number;
}

/** Demo03GradeDO。 */
export interface Demo03Grade extends BaseDoFields {
  id: bigint;
  studentId: bigint;
  name: string;
  teacher: string;
}

/** Demo03Student*PageReqVO（normal、erp、inner 相同）。 */
export interface Demo03StudentPageQuery {
  page: PageParam;
  name: string | null;
  sex: number | null;
  description: string | null;
  createTime: TimeRange;
}

const STUDENT_COLUMNS = ['id', 'name', 'sex', 'birthday', 'description', 'create_time'];
const AUDIT_COLUMNS = ['create_time', 'update_time', 'creator', 'updater', 'deleted'];
const COURSE_COLUMNS = [...AUDIT_COLUMNS, 'id', 'student_id', 'name', 'score'];
const GRADE_COLUMNS = [...AUDIT_COLUMNS, 'id', 'student_id', 'name', 'teacher'];

function toStudent(row: Row, clock: ZoneClock): Demo03Student {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    sex: toInt(row.sex),
    birthday: clock.parse(String(row.birthday)),
    description: String(row.description),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toBaseFields(row: Row, clock: ZoneClock): BaseDoFields {
  return {
    createTime: clock.parse(String(row.create_time)),
    updateTime: clock.parse(String(row.update_time)),
    creator: toStringOrNull(row.creator),
    updater: toStringOrNull(row.updater),
    deleted: bitToBoolean(row.deleted),
  };
}

function toCourse(row: Row, clock: ZoneClock): Demo03Course {
  return {
    ...toBaseFields(row, clock),
    id: toBigInt(row.id),
    studentId: toBigInt(row.student_id),
    name: String(row.name),
    score: toInt(row.score),
  };
}

function toGrade(row: Row, clock: ZoneClock): Demo03Grade {
  return {
    ...toBaseFields(row, clock),
    id: toBigInt(row.id),
    studentId: toBigInt(row.student_id),
    name: String(row.name),
    teacher: String(row.teacher),
  };
}

function selectFrom(manager: EntityManager, ts: TenantScope, table: string): SelectQueryBuilder<ObjectLiteral> {
  return notDeleted(applyTenant(manager.createQueryBuilder().from(table, 't'), ts, 't'), 't');
}

function updateById(manager: EntityManager, ts: TenantScope, table: string, id: bigint, values: Record<string, unknown>): Promise<number> {
  const query = notDeleted(applyTenant(manager.createQueryBuilder().update(table), ts)).andWhere('id = :id', { id: sqlValue(id) });
  return executeUpdate(query, values);
}

/** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）；空集合不执行。 */
function deleteByIds(manager: EntityManager, ts: TenantScope, table: string, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
  if (ids.length === 0) {
    return Promise.resolve(0);
  }
  const query = applyTenant(manager.createQueryBuilder().update(table), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
  return markDeleted(query, audit);
}

/** delete(Wrapper) / deleteBatch(字段, 值集合)：按学生编号逻辑删除，不填充审计列；空集合不执行。 */
function deleteByStudentIds(manager: EntityManager, ts: TenantScope, table: string, studentIds: readonly bigint[]): Promise<number> {
  if (studentIds.length === 0) {
    return Promise.resolve(0);
  }
  const query = applyTenant(manager.createQueryBuilder().update(table), ts).andWhere('student_id IN (:...studentIds)', { studentIds: sqlValue(studentIds) });
  return markDeleted(query);
}

@Injectable()
export class Demo03StudentRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return selectFrom(manager, ts, DemoTables.DEMO03_STUDENT);
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Demo03Student | null> {
    const rows = await this.select(manager, ts).andWhere('t.id = :id', { id: sqlValue(id) }).select(demoColumns('t', STUDENT_COLUMNS)).limit(1).getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toStudent(row, clock);
  }

  /** selectByIds（IN，按主键升序）；空集合不查（调用方先按 Java 的 `IN ()` 报系统异常）。 */
  async selectByIds(manager: EntityManager, ts: TenantScope, clock: ZoneClock, ids: readonly bigint[]): Promise<Demo03Student[]> {
    if (ids.length === 0) {
      return [];
    }
    const query = whereIn(this.select(manager, ts), 't.id', ids).select(demoColumns('t', STUDENT_COLUMNS)).orderBy('t.id');
    return (await query.getRawMany<Row>()).map((row) => toStudent(row, clock));
  }

  /** Demo03Student*Mapper#selectPage：name 模糊，sex、description 相等，createTime 区间，按 id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: Demo03StudentPageQuery): Promise<PageResult<Demo03Student>> {
    return selectPage(
      () => {
        const query = likeIfPresent(this.select(manager, ts), 't.name', req.name);
        return betweenIfPresent(eqIfPresent(eqIfPresent(query, 't.sex', req.sex), 't.description', req.description), 't.create_time', req.createTime);
      },
      demoColumns('t', STUDENT_COLUMNS),
      [['t.id', 'DESC']],
      req.page,
      (row) => toStudent(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DemoTables.DEMO03_STUDENT, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    return updateById(manager, ts, DemoTables.DEMO03_STUDENT, id, values);
  }

  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return deleteByIds(manager, ts, DemoTables.DEMO03_STUDENT, ids, audit);
  }
}

@Injectable()
export class Demo03CourseRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return selectFrom(manager, ts, DemoTables.DEMO03_COURSE);
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Demo03Course | null> {
    const rows = await this.select(manager, ts).andWhere('t.id = :id', { id: sqlValue(id) }).select(demoColumns('t', COURSE_COLUMNS)).limit(1).getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toCourse(row, clock);
  }

  /** selectListByStudentId（MyBatis 不排序，这里按主键升序保证稳定）。 */
  async selectListByStudentId(manager: EntityManager, ts: TenantScope, clock: ZoneClock, studentId: bigint): Promise<Demo03Course[]> {
    const query = this.select(manager, ts).andWhere('t.student_id = :studentId', { studentId: sqlValue(studentId) }).select(demoColumns('t', COURSE_COLUMNS)).orderBy('t.id');
    return (await query.getRawMany<Row>()).map((row) => toCourse(row, clock));
  }

  /** Demo03CourseErpMapper#selectPage：按学生编号，id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, page: PageParam, studentId: bigint): Promise<PageResult<Demo03Course>> {
    return selectPage(
      () => this.select(manager, ts).andWhere('t.student_id = :studentId', { studentId: sqlValue(studentId) }),
      demoColumns('t', COURSE_COLUMNS),
      [['t.id', 'DESC']],
      page,
      (row) => toCourse(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DemoTables.DEMO03_COURSE, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    return updateById(manager, ts, DemoTables.DEMO03_COURSE, id, values);
  }

  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return deleteByIds(manager, ts, DemoTables.DEMO03_COURSE, ids, audit);
  }

  deleteByStudentIds(manager: EntityManager, ts: TenantScope, studentIds: readonly bigint[]): Promise<number> {
    return deleteByStudentIds(manager, ts, DemoTables.DEMO03_COURSE, studentIds);
  }
}

@Injectable()
export class Demo03GradeRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return selectFrom(manager, ts, DemoTables.DEMO03_GRADE);
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Demo03Grade | null> {
    const rows = await this.select(manager, ts).andWhere('t.id = :id', { id: sqlValue(id) }).select(demoColumns('t', GRADE_COLUMNS)).limit(1).getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toGrade(row, clock);
  }

  /** selectByStudentId（MyBatis-Plus selectOne）：多于一行时 Java 抛 TooManyResultsException，按系统异常。 */
  async selectByStudentId(manager: EntityManager, ts: TenantScope, clock: ZoneClock, studentId: bigint | null): Promise<Demo03Grade | null> {
    if (studentId === null) {
      // eq(student_id, null) 生成 `student_id = NULL`，查不到行
      return null;
    }
    const query = this.select(manager, ts).andWhere('t.student_id = :studentId', { studentId: sqlValue(studentId) }).select(demoColumns('t', GRADE_COLUMNS)).orderBy('t.id').limit(2);
    const rows = (await query.getRawMany<Row>()).map((row) => toGrade(row, clock));
    if (rows.length > 1) {
      throw new SystemError('Demo03GradeMapper#selectByStudentId 查到多行（TooManyResultsException）');
    }
    return rows[0] ?? null;
  }

  /** Demo03GradeErpMapper#selectPage：按学生编号，id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, page: PageParam, studentId: bigint): Promise<PageResult<Demo03Grade>> {
    return selectPage(
      () => this.select(manager, ts).andWhere('t.student_id = :studentId', { studentId: sqlValue(studentId) }),
      demoColumns('t', GRADE_COLUMNS),
      [['t.id', 'DESC']],
      page,
      (row) => toGrade(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, DemoTables.DEMO03_GRADE, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    return updateById(manager, ts, DemoTables.DEMO03_GRADE, id, values);
  }

  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return deleteByIds(manager, ts, DemoTables.DEMO03_GRADE, ids, audit);
  }

  deleteByStudentIds(manager: EntityManager, ts: TenantScope, studentIds: readonly bigint[]): Promise<number> {
    return deleteByStudentIds(manager, ts, DemoTables.DEMO03_GRADE, studentIds);
  }
}
