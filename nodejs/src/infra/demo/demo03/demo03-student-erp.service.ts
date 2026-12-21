/**
 * 学生 ERP 主子表（Demo03StudentErpServiceImpl）：学生与子表各有独立的增删改查接口。学生的创建、修改不带事务也不碰子表，
 * 删除学生（单个、批量）在事务里连同课程、班级一起删。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { exception, SystemError } from '../../../framework/common/exception/service-exception.js';
import type { PageParam } from '../../../framework/common/pojo/page-param.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../../framework/db/columns.js';
import { transaction } from '../../../framework/db/database.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../../framework/web/binding/request-params.js';
import { insertAuditKeeping } from '../demo.common.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo03CourseDO, Demo03GradeDO, Demo03StudentErpSaveReqVO } from './demo03.dto.js';
import {
  type Demo03Course,
  Demo03CourseRepository,
  type Demo03Grade,
  Demo03GradeRepository,
  type Demo03Student,
  type Demo03StudentPageQuery,
  Demo03StudentRepository,
} from './demo03.repository.js';
import { studentInsertValues, studentUpdateValues, validateDemo03StudentExists, validateDemo03StudentListExists } from './demo03-student.support.js';

/** deleteByIds(ids)：集合为空时 MyBatis 生成 `IN ()`，按系统异常；null 成员匹配不到行。 */
function requireNonEmpty(ids: LongList, name: string): void {
  if (ids.empty) {
    throw new SystemError(`${name} 的编号集合为空（IN ()）`);
  }
}

@Injectable()
export class Demo03StudentErpService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(Demo03StudentRepository) private readonly students: Demo03StudentRepository,
    @Inject(Demo03CourseRepository) private readonly courses: Demo03CourseRepository,
    @Inject(Demo03GradeRepository) private readonly grades: Demo03GradeRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** createDemo03Student：只插入学生（没有事务、不带子表）。 */
  async createDemo03Student(ts: TenantScope, operator: bigint | null, req: Demo03StudentErpSaveReqVO): Promise<bigint> {
    const values = studentInsertValues(req, this.clock, operator);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.students.insert(this.manager, ts, values));
  }

  /** updateDemo03Student：校验存在，只更新学生。 */
  async updateDemo03Student(ts: TenantScope, operator: bigint | null, req: Demo03StudentErpSaveReqVO): Promise<void> {
    const id = await validateDemo03StudentExists(this.students, this.manager, ts, this.clock, req.id);
    await this.students.updateById(this.manager, ts, id, studentUpdateValues(req, this.clock, operator));
  }

  /** deleteDemo03Student（@Transactional）：删除学生，再删除课程与班级。 */
  deleteDemo03Student(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      await validateDemo03StudentExists(this.students, manager, ts, this.clock, id);
      await this.students.deleteByIds(manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
      await this.courses.deleteByStudentIds(manager, ts, [id]);
      await this.grades.deleteByStudentIds(manager, ts, [id]);
    });
  }

  /** deleteDemo03StudentList（@Transactional）：每个学生都要存在，再批量删除学生、课程与班级。 */
  deleteDemo03StudentList(ts: TenantScope, operator: bigint | null, ids: LongList): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      await validateDemo03StudentListExists(this.students, manager, ts, this.clock, ids);
      await this.students.deleteByIds(manager, ts, ids.values, updateAudit(this.clock.format(new Date()), operator));
      await this.courses.deleteByStudentIds(manager, ts, ids.values);
      await this.grades.deleteByStudentIds(manager, ts, ids.values);
    });
  }

  /** getDemo03Student。 */
  getDemo03Student(ts: TenantScope, id: bigint): Promise<Demo03Student | null> {
    return this.students.selectById(this.manager, ts, this.clock, id);
  }

  /** getDemo03StudentPage。 */
  getDemo03StudentPage(ts: TenantScope, req: Demo03StudentPageQuery): Promise<PageResult<Demo03Student>> {
    return this.students.selectPage(this.manager, ts, this.clock, req);
  }

  // ==================== 子表（学生课程） ====================

  /** getDemo03CoursePage：按学生编号分页，id 倒序。 */
  getDemo03CoursePage(ts: TenantScope, page: PageParam, studentId: bigint): Promise<PageResult<Demo03Course>> {
    return this.courses.selectPage(this.manager, ts, this.clock, page, studentId);
  }

  /** createDemo03Course：原样 insert 请求体（不调 `clean()`，请求里的审计字段保留），不校验学生是否存在。 */
  async createDemo03Course(ts: TenantScope, operator: bigint | null, course: Demo03CourseDO): Promise<bigint> {
    const values: Record<string, unknown> = { ...insertAuditKeeping(this.clock.format(new Date()), operator, course, this.clock) };
    setIfNotNull(values, 'student_id', course.studentId);
    setIfNotNull(values, 'name', course.name);
    setIfNotNull(values, 'score', course.score);
    putRequestedId(values, course.id);
    return insertedId(course.id, await this.courses.insert(this.manager, ts, values));
  }

  /** updateDemo03Course：校验存在，`clean()` 后 updateById。 */
  async updateDemo03Course(ts: TenantScope, operator: bigint | null, course: Demo03CourseDO): Promise<void> {
    const id = await this.validateDemo03CourseExists(ts, course.id);
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
    setIfNotNull(values, 'student_id', course.studentId);
    setIfNotNull(values, 'name', course.name);
    setIfNotNull(values, 'score', course.score);
    await this.courses.updateById(this.manager, ts, id, values);
  }

  /** deleteDemo03Course：不校验存在。 */
  async deleteDemo03Course(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.courses.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** deleteDemo03CourseList：不校验存在。 */
  async deleteDemo03CourseList(ts: TenantScope, operator: bigint | null, ids: LongList): Promise<void> {
    requireNonEmpty(ids, 'Demo03CourseErpMapper#deleteByIds');
    await this.courses.deleteByIds(this.manager, ts, ids.values, updateAudit(this.clock.format(new Date()), operator));
  }

  /** getDemo03Course。 */
  getDemo03Course(ts: TenantScope, id: bigint): Promise<Demo03Course | null> {
    return this.courses.selectById(this.manager, ts, this.clock, id);
  }

  private async validateDemo03CourseExists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getDemo03Course(ts, id)) === null) {
      throw exception(DemoErrorCodes.DEMO03_COURSE_NOT_EXISTS);
    }
    return id;
  }

  // ==================== 子表（学生班级） ====================

  /** getDemo03GradePage：按学生编号分页，id 倒序。 */
  getDemo03GradePage(ts: TenantScope, page: PageParam, studentId: bigint): Promise<PageResult<Demo03Grade>> {
    return this.grades.selectPage(this.manager, ts, this.clock, page, studentId);
  }

  /** createDemo03Grade：同一学生已有班级时报已存在，否则原样 insert（审计字段保留）。 */
  async createDemo03Grade(ts: TenantScope, operator: bigint | null, grade: Demo03GradeDO): Promise<bigint> {
    if ((await this.grades.selectByStudentId(this.manager, ts, this.clock, grade.studentId)) !== null) {
      throw exception(DemoErrorCodes.DEMO03_GRADE_EXISTS);
    }
    const values: Record<string, unknown> = { ...insertAuditKeeping(this.clock.format(new Date()), operator, grade, this.clock) };
    setIfNotNull(values, 'student_id', grade.studentId);
    setIfNotNull(values, 'name', grade.name);
    setIfNotNull(values, 'teacher', grade.teacher);
    putRequestedId(values, grade.id);
    return insertedId(grade.id, await this.grades.insert(this.manager, ts, values));
  }

  /** updateDemo03Grade：校验存在，`clean()` 后 updateById。 */
  async updateDemo03Grade(ts: TenantScope, operator: bigint | null, grade: Demo03GradeDO): Promise<void> {
    const id = await this.validateDemo03GradeExists(ts, grade.id);
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
    setIfNotNull(values, 'student_id', grade.studentId);
    setIfNotNull(values, 'name', grade.name);
    setIfNotNull(values, 'teacher', grade.teacher);
    await this.grades.updateById(this.manager, ts, id, values);
  }

  /** deleteDemo03Grade：不校验存在。 */
  async deleteDemo03Grade(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.grades.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** deleteDemo03GradeList：不校验存在。 */
  async deleteDemo03GradeList(ts: TenantScope, operator: bigint | null, ids: LongList): Promise<void> {
    requireNonEmpty(ids, 'Demo03GradeErpMapper#deleteByIds');
    await this.grades.deleteByIds(this.manager, ts, ids.values, updateAudit(this.clock.format(new Date()), operator));
  }

  /** getDemo03Grade。 */
  getDemo03Grade(ts: TenantScope, id: bigint): Promise<Demo03Grade | null> {
    return this.grades.selectById(this.manager, ts, this.clock, id);
  }

  private async validateDemo03GradeExists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getDemo03Grade(ts, id)) === null) {
      throw exception(DemoErrorCodes.DEMO03_GRADE_NOT_EXISTS);
    }
    return id;
  }
}
