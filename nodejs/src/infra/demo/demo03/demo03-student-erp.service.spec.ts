import 'reflect-metadata';

import type { DataSource, EntityManager } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { type ServiceException, SystemError } from '../../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { LongList } from '../../../framework/web/binding/request-params.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo03CourseDO, Demo03GradeDO, Demo03StudentErpSaveReqVO } from './demo03.dto.js';
import type { Demo03Course, Demo03CourseRepository, Demo03Grade, Demo03GradeRepository, Demo03Student, Demo03StudentRepository } from './demo03.repository.js';
import { Demo03StudentErpService } from './demo03-student-erp.service.js';

const clock = new ZoneClock('Asia/Shanghai');
const ts = TenantScope.of(1n);
const time = new Date(1_700_000_000_000);

async function failure(promise: Promise<unknown>): Promise<ServiceException | SystemError> {
  try {
    await promise;
  } catch (error) {
    return error as ServiceException | SystemError;
  }
  throw new Error('应当失败');
}

interface Call {
  op: string;
  args: unknown[];
}

const student = (id: bigint): Demo03Student => ({ id, name: 's', sex: 1, birthday: time, description: 'd', createTime: time });
const course = (id: bigint, studentId: bigint): Demo03Course => ({ id, studentId, name: 'c', score: 1, createTime: time, updateTime: time, creator: '1', updater: '1', deleted: false });
const grade = (id: bigint, studentId: bigint): Demo03Grade => ({ id, studentId, name: 'g', teacher: 't', createTime: time, updateTime: time, creator: '1', updater: '1', deleted: false });
const courseDO = (overrides: Partial<Demo03CourseDO>): Demo03CourseDO => ({ createTime: null, updateTime: null, creator: null, updater: null, deleted: null, id: null, studentId: null, name: null, score: null, ...overrides });
const gradeDO = (overrides: Partial<Demo03GradeDO>): Demo03GradeDO => ({ createTime: null, updateTime: null, creator: null, updater: null, deleted: null, id: null, studentId: null, name: null, teacher: null, ...overrides });
const studentReq = (overrides: Partial<Demo03StudentErpSaveReqVO> = {}): Demo03StudentErpSaveReqVO => ({ id: null, name: '学生', sex: 1, birthday: '2000-01-01 00:00:00', description: '简介', ...overrides });
const longs = (...ids: bigint[]): LongList => new LongList(ids, -1);

function build(data: { students?: Demo03Student[]; courses?: Demo03Course[]; grades?: Demo03Grade[] } = {}) {
  const calls: Call[] = [];
  const rec = (op: string, ...args: unknown[]) => calls.push({ op, args });
  const students = data.students ?? [];
  const courses = data.courses ?? [];
  const grades = data.grades ?? [];
  const dataSource = {
    manager: { marker: 'outside' } as unknown as EntityManager,
    transaction: async <T>(work: (manager: EntityManager) => Promise<T>): Promise<T> => {
      rec('tx-begin');
      try {
        const result = await work({ marker: 'tx' } as unknown as EntityManager);
        rec('tx-commit');
        return result;
      } catch (error) {
        rec('tx-rollback');
        throw error;
      }
    },
  } as unknown as DataSource;
  const studentRepo = {
    selectById: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => students.find((row) => row.id === id) ?? null,
    selectByIds: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, ids: readonly bigint[]) => students.filter((row) => ids.includes(row.id)),
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('student.insert', values);
      return 100n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      rec('student.update', id, values);
      return 1;
    },
    deleteByIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[]) => {
      rec('student.delete', [...ids]);
      return ids.length;
    },
  } as unknown as Demo03StudentRepository;
  const courseRepo = {
    selectById: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => courses.find((row) => row.id === id) ?? null,
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('course.insert', values);
      return 200n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      rec('course.update', id, values);
      return 1;
    },
    deleteByIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>) => {
      rec('course.delete', [...ids], audit);
      return ids.length;
    },
    deleteByStudentIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[]) => {
      rec('course.deleteByStudent', [...ids]);
      return 0;
    },
  } as unknown as Demo03CourseRepository;
  const gradeRepo = {
    selectById: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => grades.find((row) => row.id === id) ?? null,
    selectByStudentId: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, studentId: bigint | null) => grades.find((row) => row.studentId === studentId) ?? null,
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('grade.insert', values);
      return 300n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      rec('grade.update', id, values);
      return 1;
    },
    deleteByIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[]) => {
      rec('grade.delete', [...ids]);
      return ids.length;
    },
    deleteByStudentIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[]) => {
      rec('grade.deleteByStudent', [...ids]);
      return 0;
    },
  } as unknown as Demo03GradeRepository;
  return { service: new Demo03StudentErpService(dataSource, studentRepo, courseRepo, gradeRepo, clock), calls };
}

const ops = (calls: Call[]): string[] => calls.map((call) => call.op);

describe('Demo03StudentErpService 学生', () => {
  it('创建、修改不开事务也不碰子表', async () => {
    const { service, calls } = build({ students: [student(1n)] });
    expect(await service.createDemo03Student(ts, 9n, studentReq())).toBe(100n);
    await service.updateDemo03Student(ts, 9n, studentReq({ id: 1n }));
    expect(ops(calls)).toEqual(['student.insert', 'student.update']);
  });

  it('修改：学生不存在报 DEMO03_STUDENT_NOT_EXISTS', async () => {
    const { service } = build();
    expect(await failure(service.updateDemo03Student(ts, 9n, studentReq({ id: 1n })))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
  });

  it('删除与批量删除：事务内连同课程、班级一起删', async () => {
    const single = build({ students: [student(1n)] });
    await single.service.deleteDemo03Student(ts, 9n, 1n);
    expect(ops(single.calls)).toEqual(['tx-begin', 'student.delete', 'course.deleteByStudent', 'grade.deleteByStudent', 'tx-commit']);
    const batch = build({ students: [student(1n), student(2n)] });
    await batch.service.deleteDemo03StudentList(ts, 9n, longs(1n, 2n));
    expect(ops(batch.calls)).toEqual(['tx-begin', 'student.delete', 'course.deleteByStudent', 'grade.deleteByStudent', 'tx-commit']);
  });

  it('批量删除：编号不全存在报不存在，空集合是系统异常', async () => {
    const { service } = build({ students: [student(1n)] });
    expect(await failure(service.deleteDemo03StudentList(ts, 9n, longs(1n, 2n)))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    expect(await failure(service.deleteDemo03StudentList(ts, 9n, new LongList([], -1)))).toBeInstanceOf(SystemError);
  });
});

describe('Demo03StudentErpService 课程子表', () => {
  it('创建：不校验学生，保留请求里的审计字段，缺省的取当前用户', async () => {
    const { service, calls } = build();
    expect(await service.createDemo03Course(ts, 9n, courseDO({ studentId: 5n, name: '语文', score: 90, creator: 'x' }))).toBe(200n);
    expect(calls[0]!.args[0]).toMatchObject({ student_id: 5n, name: '语文', score: 90, creator: 'x', updater: '9' });
  });

  it('修改：课程不存在报 DEMO03_COURSE_NOT_EXISTS，存在则只更新非 null 字段', async () => {
    const missing = build();
    expect(await failure(missing.service.updateDemo03Course(ts, 9n, courseDO({ id: 1n })))).toMatchObject({ code: DemoErrorCodes.DEMO03_COURSE_NOT_EXISTS.code });
    expect(await failure(missing.service.updateDemo03Course(ts, 9n, courseDO({ id: null })))).toMatchObject({ code: DemoErrorCodes.DEMO03_COURSE_NOT_EXISTS.code });
    const ok = build({ courses: [course(1n, 5n)] });
    await ok.service.updateDemo03Course(ts, 9n, courseDO({ id: 1n, name: '改' }));
    expect(ok.calls[0]!.args[0]).toBe(1n);
    expect(ok.calls[0]!.args[1]).toMatchObject({ name: '改', updater: '9' });
    expect(ok.calls[0]!.args[1]).not.toHaveProperty('score');
  });

  it('删除与批量删除不校验存在，批量空集合是系统异常', async () => {
    const { service, calls } = build();
    await service.deleteDemo03Course(ts, 9n, 1n);
    await service.deleteDemo03CourseList(ts, 9n, longs(1n, 2n));
    expect(ops(calls)).toEqual(['course.delete', 'course.delete']);
    expect(await failure(service.deleteDemo03CourseList(ts, 9n, new LongList([], -1)))).toBeInstanceOf(SystemError);
  });
});

describe('Demo03StudentErpService 班级子表', () => {
  it('创建：同一学生已有班级报 DEMO03_GRADE_EXISTS', async () => {
    const { service, calls } = build({ grades: [grade(1n, 5n)] });
    expect(await failure(service.createDemo03Grade(ts, 9n, gradeDO({ studentId: 5n })))).toMatchObject({ code: DemoErrorCodes.DEMO03_GRADE_EXISTS.code });
    expect(calls).toHaveLength(0);
  });

  it('创建：没有班级时插入，保留请求里的审计字段', async () => {
    const { service, calls } = build();
    expect(await service.createDemo03Grade(ts, 9n, gradeDO({ studentId: 5n, name: '一班', teacher: 't', updater: 'x' }))).toBe(300n);
    expect(calls[0]!.args[0]).toMatchObject({ student_id: 5n, name: '一班', creator: '9', updater: 'x' });
  });

  it('修改：班级不存在报 DEMO03_GRADE_NOT_EXISTS，存在则更新', async () => {
    const missing = build();
    expect(await failure(missing.service.updateDemo03Grade(ts, 9n, gradeDO({ id: 1n })))).toMatchObject({ code: DemoErrorCodes.DEMO03_GRADE_NOT_EXISTS.code });
    const ok = build({ grades: [grade(1n, 5n)] });
    await ok.service.updateDemo03Grade(ts, 9n, gradeDO({ id: 1n, teacher: '新' }));
    expect(ok.calls[0]!.args[1]).toMatchObject({ teacher: '新', updater: '9' });
  });

  it('删除与批量删除不校验存在，批量空集合是系统异常', async () => {
    const { service, calls } = build();
    await service.deleteDemo03Grade(ts, 9n, 1n);
    await service.deleteDemo03GradeList(ts, 9n, longs(1n));
    expect(ops(calls)).toEqual(['grade.delete', 'grade.delete']);
    expect(await failure(service.deleteDemo03GradeList(ts, 9n, new LongList([], -1)))).toBeInstanceOf(SystemError);
  });
});
