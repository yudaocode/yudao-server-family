/**
 * 学生主子表（Demo03StudentNormalServiceImpl、Demo03StudentInnerServiceImpl）：学生与子表（课程列表、班级）在同一个
 * 事务里写。Java 基线里 normal 与 inner 两个实现的逻辑逐行相同，这里共用一个服务，两个控制器各自挂在 `/infra/demo03-student-normal`、
 * `/infra/demo03-student-inner` 下。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../../framework/db/columns.js';
import { transaction } from '../../../framework/db/database.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../../framework/web/binding/request-params.js';
import { insertAuditKeeping } from '../demo.common.js';
import type { Demo03CourseDO, Demo03GradeDO, Demo03StudentSaveReqVO } from './demo03.dto.js';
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

/** List#forEach 遇到 null 成员或 null 列表时的 NPE：系统异常（事务内，学生已写入的部分随之回滚）。 */
function nonNullItems<T>(list: ReadonlyArray<T | null> | null, name: string): T[] {
  if (list === null) {
    throw new SystemError(`${name} 为 null（NullPointerException）`);
  }
  return list.map((item) => {
    if (item === null) {
      throw new SystemError(`${name} 含 null 成员（NullPointerException）`);
    }
    return item;
  });
}

@Injectable()
export class Demo03StudentMasterSubService {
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

  /** createDemo03Student（@Transactional）：插入学生，再插入课程列表与班级。 */
  createDemo03Student(ts: TenantScope, operator: bigint | null, req: Demo03StudentSaveReqVO): Promise<bigint> {
    return transaction(this.dataSource, async (manager) => {
      const values = studentInsertValues(req, this.clock, operator);
      putRequestedId(values, req.id);
      const id = insertedId(req.id, await this.students.insert(manager, ts, values));
      await this.createDemo03CourseList(manager, ts, operator, id, req.demo03Courses);
      await this.createDemo03Grade(manager, ts, operator, id, req.demo03Grade);
      return id;
    });
  }

  /** updateDemo03Student（@Transactional）：校验存在，更新学生，再更新课程列表（差异比对）与班级。 */
  updateDemo03Student(ts: TenantScope, operator: bigint | null, req: Demo03StudentSaveReqVO): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      const id = await validateDemo03StudentExists(this.students, manager, ts, this.clock, req.id);
      await this.students.updateById(manager, ts, id, studentUpdateValues(req, this.clock, operator));
      await this.updateDemo03CourseList(manager, ts, operator, id, req.demo03Courses);
      await this.updateDemo03Grade(manager, ts, operator, id, req.demo03Grade);
    });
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

  /** getDemo03CourseListByStudentId。 */
  getDemo03CourseListByStudentId(ts: TenantScope, studentId: bigint): Promise<Demo03Course[]> {
    return this.courses.selectListByStudentId(this.manager, ts, this.clock, studentId);
  }

  /** createDemo03CourseList：`setStudentId(...).clean()` 后 insertBatch，请求里的审计字段清掉，id 照写。 */
  private async createDemo03CourseList(manager: EntityManager, ts: TenantScope, operator: bigint | null, studentId: bigint, list: ReadonlyArray<Demo03CourseDO | null> | null): Promise<void> {
    const items = nonNullItems(list, 'demo03Courses');
    for (const item of items) {
      const values: Record<string, unknown> = { student_id: studentId, ...insertAudit(this.clock.format(new Date()), operator) };
      setIfNotNull(values, 'name', item.name);
      setIfNotNull(values, 'score', item.score);
      putRequestedId(values, item.id);
      await this.courses.insert(manager, ts, values);
    }
  }

  /**
   * updateDemo03CourseList：按编号与库里的旧列表比对（diffList），先批量添加，再批量修改，最后批量删除。
   * 新列表里编号为 null 或不在旧列表里的成员是新增；旧列表里不在新列表的成员删除。
   */
  private async updateDemo03CourseList(manager: EntityManager, ts: TenantScope, operator: bigint | null, studentId: bigint, list: ReadonlyArray<Demo03CourseDO | null> | null): Promise<void> {
    const items = nonNullItems(list, 'demo03Courses');
    const oldList = await this.courses.selectListByStudentId(manager, ts, this.clock, studentId);
    const toCreate = [...items];
    const toUpdate: Array<[bigint, Demo03CourseDO]> = [];
    const toDelete: bigint[] = [];
    for (const old of oldList) {
      const index = toCreate.findIndex((item) => item.id !== null && item.id === old.id);
      if (index < 0) {
        toDelete.push(old.id);
        continue;
      }
      toUpdate.push([old.id, toCreate.splice(index, 1)[0] as Demo03CourseDO]);
    }
    for (const item of toCreate) {
      const values: Record<string, unknown> = { student_id: studentId, ...insertAudit(this.clock.format(new Date()), operator) };
      setIfNotNull(values, 'name', item.name);
      setIfNotNull(values, 'score', item.score);
      putRequestedId(values, item.id);
      await this.courses.insert(manager, ts, values);
    }
    for (const [id, item] of toUpdate) {
      const values: Record<string, unknown> = { student_id: studentId, ...updateAudit(this.clock.format(new Date()), operator) };
      setIfNotNull(values, 'name', item.name);
      setIfNotNull(values, 'score', item.score);
      await this.courses.updateById(manager, ts, id, values);
    }
    if (toDelete.length > 0) {
      await this.courses.deleteByIds(manager, ts, toDelete, updateAudit(this.clock.format(new Date()), operator));
    }
  }

  // ==================== 子表（学生班级） ====================

  /** getDemo03GradeByStudentId。 */
  getDemo03GradeByStudentId(ts: TenantScope, studentId: bigint): Promise<Demo03Grade | null> {
    return this.grades.selectByStudentId(this.manager, ts, this.clock, studentId);
  }

  /** createDemo03Grade：为 null 不处理；只设学生编号，不调 `clean()`，请求里的审计字段保留。 */
  private async createDemo03Grade(manager: EntityManager, ts: TenantScope, operator: bigint | null, studentId: bigint, grade: Demo03GradeDO | null): Promise<void> {
    if (grade === null) {
      return;
    }
    const values: Record<string, unknown> = { student_id: studentId, ...insertAuditKeeping(this.clock.format(new Date()), operator, grade, this.clock) };
    setIfNotNull(values, 'name', grade.name);
    setIfNotNull(values, 'teacher', grade.teacher);
    putRequestedId(values, grade.id);
    await this.grades.insert(manager, ts, values);
  }

  /**
   * updateDemo03Grade：为 null 不处理（也不删除已有班级）；`setStudentId(...).clean()` 后 insertOrUpdate：编号为 null、
   * 或按编号查不到时插入，否则按编号更新。
   */
  private async updateDemo03Grade(manager: EntityManager, ts: TenantScope, operator: bigint | null, studentId: bigint, grade: Demo03GradeDO | null): Promise<void> {
    if (grade === null) {
      return;
    }
    const now = this.clock.format(new Date());
    if (grade.id === null || (await this.grades.selectById(manager, ts, this.clock, grade.id)) === null) {
      const values: Record<string, unknown> = { student_id: studentId, ...insertAudit(now, operator) };
      setIfNotNull(values, 'name', grade.name);
      setIfNotNull(values, 'teacher', grade.teacher);
      putRequestedId(values, grade.id);
      await this.grades.insert(manager, ts, values);
      return;
    }
    const values: Record<string, unknown> = { student_id: studentId, ...updateAudit(now, operator) };
    setIfNotNull(values, 'name', grade.name);
    setIfNotNull(values, 'teacher', grade.teacher);
    await this.grades.updateById(manager, ts, grade.id, values);
  }
}
