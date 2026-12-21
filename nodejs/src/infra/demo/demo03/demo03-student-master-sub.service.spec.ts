import 'reflect-metadata';

import type { DataSource, EntityManager } from 'typeorm';
import { describe, expect, it } from 'vitest';

import { type ServiceException, SystemError } from '../../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { LongList } from '../../../framework/web/binding/request-params.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo03CourseDO, Demo03GradeDO, Demo03StudentSaveReqVO } from './demo03.dto.js';
import type { Demo03Course, Demo03CourseRepository, Demo03Grade, Demo03GradeRepository, Demo03Student, Demo03StudentRepository } from './demo03.repository.js';
import { Demo03StudentMasterSubService } from './demo03-student-master-sub.service.js';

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

function student(id: bigint): Demo03Student {
  return { id, name: 's', sex: 1, birthday: time, description: 'd', createTime: time };
}

function course(id: bigint, studentId: bigint): Demo03Course {
  return { id, studentId, name: 'c', score: 1, createTime: time, updateTime: time, creator: '1', updater: '1', deleted: false };
}

function grade(id: bigint, studentId: bigint): Demo03Grade {
  return { id, studentId, name: 'g', teacher: 't', createTime: time, updateTime: time, creator: '1', updater: '1', deleted: false };
}

function courseDO(overrides: Partial<Demo03CourseDO>): Demo03CourseDO {
  return { createTime: null, updateTime: null, creator: null, updater: null, deleted: null, id: null, studentId: null, name: null, score: null, ...overrides };
}

function gradeDO(overrides: Partial<Demo03GradeDO>): Demo03GradeDO {
  return { createTime: null, updateTime: null, creator: null, updater: null, deleted: null, id: null, studentId: null, name: null, teacher: null, ...overrides };
}

function saveReq(overrides: Partial<Demo03StudentSaveReqVO> = {}): Demo03StudentSaveReqVO {
  return { id: null, name: '学生', sex: 1, birthday: '2000-01-01 00:00:00', description: '简介', demo03Courses: [], demo03Grade: null, ...overrides };
}

function build(data: { students?: Demo03Student[]; courses?: Demo03Course[]; grades?: Demo03Grade[] } = {}) {
  const calls: Call[] = [];
  const rec = (op: string, ...args: unknown[]) => calls.push({ op, args });
  const students = data.students ?? [];
  const courses = data.courses ?? [];
  const grades = data.grades ?? [];
  const inTx = { marker: 'tx' } as unknown as EntityManager;
  const outside = { marker: 'outside' } as unknown as EntityManager;
  let inTransaction = 0;
  const dataSource = {
    manager: outside,
    transaction: async <T>(work: (manager: EntityManager) => Promise<T>): Promise<T> => {
      rec('tx-begin');
      inTransaction += 1;
      try {
        const result = await work(inTx);
        rec('tx-commit');
        return result;
      } catch (error) {
        rec('tx-rollback');
        throw error;
      } finally {
        inTransaction -= 1;
      }
    },
  } as unknown as DataSource;
  const studentRepo = {
    selectById: async (m: EntityManager, _t: TenantScope, _c: ZoneClock, id: bigint) => {
      expect(m).toBe(inTransaction > 0 ? inTx : outside);
      return students.find((row) => row.id === id) ?? null;
    },
    selectByIds: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, ids: readonly bigint[]) => students.filter((row) => ids.includes(row.id)),
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('student.insert', values);
      return (values.id as bigint | undefined) ?? 100n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      rec('student.update', id, values);
      return 1;
    },
    deleteByIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>) => {
      rec('student.delete', [...ids], audit);
      return ids.length;
    },
  } as unknown as Demo03StudentRepository;
  let courseSeq = 200n;
  const courseRepo = {
    selectListByStudentId: async (_m: EntityManager, _t: TenantScope, _c: ZoneClock, studentId: bigint) => courses.filter((row) => row.studentId === studentId),
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('course.insert', values);
      courseSeq += 1n;
      return (values.id as bigint | undefined) ?? courseSeq;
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
    insert: async (_m: EntityManager, _t: TenantScope, values: Record<string, unknown>) => {
      rec('grade.insert', values);
      return (values.id as bigint | undefined) ?? 300n;
    },
    updateById: async (_m: EntityManager, _t: TenantScope, id: bigint, values: Record<string, unknown>) => {
      rec('grade.update', id, values);
      return 1;
    },
    deleteByStudentIds: async (_m: EntityManager, _t: TenantScope, ids: readonly bigint[]) => {
      rec('grade.deleteByStudent', [...ids]);
      return 0;
    },
  } as unknown as Demo03GradeRepository;
  return { service: new Demo03StudentMasterSubService(dataSource, studentRepo, courseRepo, gradeRepo, clock), calls };
}

const ops = (calls: Call[]): string[] => calls.map((call) => call.op);
const longs = (...ids: bigint[]): LongList => new LongList(ids, -1);

describe('Demo03StudentMasterSubService 创建', () => {
  it('同一事务内先插学生，再插课程，最后插班级，子表带上学生编号', async () => {
    const { service, calls } = build();
    const id = await service.createDemo03Student(
      ts,
      9n,
      saveReq({ demo03Courses: [courseDO({ name: '语文', score: 90 }), courseDO({ name: '数学', score: 80 })], demo03Grade: gradeDO({ name: '一班', teacher: '王老师' }) }),
    );
    expect(id).toBe(100n);
    expect(ops(calls)).toEqual(['tx-begin', 'student.insert', 'course.insert', 'course.insert', 'grade.insert', 'tx-commit']);
    expect(calls[2]!.args[0]).toMatchObject({ student_id: 100n, name: '语文', score: 90, creator: '9' });
    expect(calls[4]!.args[0]).toMatchObject({ student_id: 100n, name: '一班', teacher: '王老师' });
  });

  it('课程 clean() 清掉请求里的审计字段，班级不 clean() 保留请求里的审计字段', async () => {
    const { service, calls } = build();
    await service.createDemo03Student(
      ts,
      9n,
      saveReq({
        demo03Courses: [courseDO({ name: '语文', creator: 'hacker' })],
        demo03Grade: gradeDO({ name: '一班', creator: 'hacker' }),
      }),
    );
    expect(calls.find((call) => call.op === 'course.insert')!.args[0]).toMatchObject({ creator: '9' });
    expect(calls.find((call) => call.op === 'grade.insert')!.args[0]).toMatchObject({ creator: 'hacker', updater: '9' });
  });

  it('班级为 null 时不插班级', async () => {
    const { service, calls } = build();
    await service.createDemo03Student(ts, 9n, saveReq({ demo03Courses: [courseDO({ name: 'a' })], demo03Grade: null }));
    expect(ops(calls)).toEqual(['tx-begin', 'student.insert', 'course.insert', 'tx-commit']);
  });

  it('课程列表为 null 或含 null 成员按系统异常（Java NPE），事务回滚', async () => {
    const first = build();
    expect(await failure(first.service.createDemo03Student(ts, 9n, saveReq({ demo03Courses: null })))).toBeInstanceOf(SystemError);
    expect(ops(first.calls)).toEqual(['tx-begin', 'student.insert', 'tx-rollback']);
    const second = build();
    expect(await failure(second.service.createDemo03Student(ts, 9n, saveReq({ demo03Courses: [null] })))).toBeInstanceOf(SystemError);
    expect(ops(second.calls)).toContain('tx-rollback');
  });
});

describe('Demo03StudentMasterSubService 修改', () => {
  it('学生不存在报 DEMO03_STUDENT_NOT_EXISTS，且不碰子表', async () => {
    const { service, calls } = build();
    const error = await failure(service.updateDemo03Student(ts, 9n, saveReq({ id: 1n })));
    expect(error).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    expect(ops(calls)).toEqual(['tx-begin', 'tx-rollback']);
  });

  it('id 为 null 同样不存在', async () => {
    const { service } = build();
    expect(await failure(service.updateDemo03Student(ts, 9n, saveReq({ id: null })))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
  });

  it('课程差异：先新增、再修改、最后删除；班级不存在则新增', async () => {
    const { service, calls } = build({ students: [student(1n)], courses: [course(10n, 1n), course(11n, 1n)] });
    await service.updateDemo03Student(
      ts,
      9n,
      saveReq({
        id: 1n,
        demo03Courses: [courseDO({ id: 10n, name: '改名' }), courseDO({ name: '新增' })],
        demo03Grade: gradeDO({ name: '新班' }),
      }),
    );
    expect(ops(calls)).toEqual(['tx-begin', 'student.update', 'course.insert', 'course.update', 'course.delete', 'grade.insert', 'tx-commit']);
    expect(calls[2]!.args[0]).toMatchObject({ student_id: 1n, name: '新增' });
    expect(calls[3]!.args).toEqual([10n, expect.objectContaining({ name: '改名', student_id: 1n, updater: '9' })]);
    expect(calls[4]!.args[0]).toEqual([11n]);
  });

  it('班级存在则更新；班级为 null 不处理也不删除已有班级', async () => {
    const withGrade = build({ students: [student(1n)], grades: [grade(30n, 1n)] });
    await withGrade.service.updateDemo03Student(ts, 9n, saveReq({ id: 1n, demo03Grade: gradeDO({ id: 30n, name: '新名' }) }));
    expect(ops(withGrade.calls)).toEqual(['tx-begin', 'student.update', 'grade.update', 'tx-commit']);
    const withoutGrade = build({ students: [student(1n)], grades: [grade(30n, 1n)] });
    await withoutGrade.service.updateDemo03Student(ts, 9n, saveReq({ id: 1n, demo03Grade: null }));
    expect(ops(withoutGrade.calls)).toEqual(['tx-begin', 'student.update', 'tx-commit']);
  });

  it('课程列表为 null 按系统异常；新列表为空数组时旧课程全部删除', async () => {
    const bad = build({ students: [student(1n)] });
    expect(await failure(bad.service.updateDemo03Student(ts, 9n, saveReq({ id: 1n, demo03Courses: null })))).toBeInstanceOf(SystemError);
    const empty = build({ students: [student(1n)], courses: [course(10n, 1n)] });
    await empty.service.updateDemo03Student(ts, 9n, saveReq({ id: 1n, demo03Courses: [] }));
    expect(ops(empty.calls)).toEqual(['tx-begin', 'student.update', 'course.delete', 'tx-commit']);
  });
});

describe('Demo03StudentMasterSubService 删除', () => {
  it('删除：学生带审计删除，再不带审计级联删课程与班级', async () => {
    const { service, calls } = build({ students: [student(1n)] });
    await service.deleteDemo03Student(ts, 9n, 1n);
    expect(ops(calls)).toEqual(['tx-begin', 'student.delete', 'course.deleteByStudent', 'grade.deleteByStudent', 'tx-commit']);
    expect(calls[1]!.args[1]).toMatchObject({ updater: '9' });
    expect(calls[2]!.args[0]).toEqual([1n]);
  });

  it('删除：学生不存在时不删任何数据', async () => {
    const { service, calls } = build();
    expect(await failure(service.deleteDemo03Student(ts, 9n, 1n))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    expect(ops(calls)).toEqual(['tx-begin', 'tx-rollback']);
  });

  it('批量删除：全部存在才删并级联', async () => {
    const { service, calls } = build({ students: [student(1n), student(2n)] });
    await service.deleteDemo03StudentList(ts, 9n, longs(1n, 2n));
    expect(ops(calls)).toEqual(['tx-begin', 'student.delete', 'course.deleteByStudent', 'grade.deleteByStudent', 'tx-commit']);
    expect(calls[2]!.args[0]).toEqual([1n, 2n]);
  });

  it('批量删除：有不存在的编号、含 null 成员或重复编号报不存在；空集合是系统异常', async () => {
    const missing = build({ students: [student(1n)] });
    expect(await failure(missing.service.deleteDemo03StudentList(ts, 9n, longs(1n, 2n)))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    const withNull = build({ students: [student(1n)] });
    expect(await failure(withNull.service.deleteDemo03StudentList(ts, 9n, new LongList([1n], 1)))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    const duplicate = build({ students: [student(1n)] });
    expect(await failure(duplicate.service.deleteDemo03StudentList(ts, 9n, longs(1n, 1n)))).toMatchObject({ code: DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS.code });
    const empty = build();
    expect(await failure(empty.service.deleteDemo03StudentList(ts, 9n, new LongList([], -1)))).toBeInstanceOf(SystemError);
  });
});
