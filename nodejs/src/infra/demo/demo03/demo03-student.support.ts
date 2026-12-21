/**
 * 学生本表的写入列与存在性校验，normal、inner（主子表同事务）与 erp（学生与子表分开）三种服务共用。
 */
import type { EntityManager } from 'typeorm';

import { exception, SystemError } from '../../../framework/common/exception/service-exception.js';
import { insertAudit, setIfNotNull, updateAudit } from '../../../framework/db/columns.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../../framework/web/binding/request-params.js';
import { localTimeOrNull } from '../demo.common.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo03StudentFields } from './demo03.dto.js';
import type { Demo03StudentRepository } from './demo03.repository.js';

function putStudentFields(values: Record<string, unknown>, req: Demo03StudentFields, clock: ZoneClock): void {
  setIfNotNull(values, 'name', req.name);
  setIfNotNull(values, 'sex', req.sex);
  setIfNotNull(values, 'birthday', localTimeOrNull(req.birthday, clock));
  setIfNotNull(values, 'description', req.description);
}

/** BeanUtils.toBean(createReqVO, Demo03StudentDO.class) 后 insert 的列：null 字段不写。 */
export function studentInsertValues(req: Demo03StudentFields, clock: ZoneClock, operator: bigint | null): Record<string, unknown> {
  const values: Record<string, unknown> = { ...insertAudit(clock.format(new Date()), operator) };
  putStudentFields(values, req, clock);
  return values;
}

/** updateById 的列：只写非 null 的字段并填充更新时间、更新人。 */
export function studentUpdateValues(req: Demo03StudentFields, clock: ZoneClock, operator: bigint | null): Record<string, unknown> {
  const values: Record<string, unknown> = { ...updateAudit(clock.format(new Date()), operator) };
  putStudentFields(values, req, clock);
  return values;
}

/** validateDemo03StudentExists(Long)：selectById(null) 查不到，同样报不存在。 */
export async function validateDemo03StudentExists(
  students: Pick<Demo03StudentRepository, 'selectById'>,
  manager: EntityManager,
  ts: TenantScope,
  clock: ZoneClock,
  id: bigint | null,
): Promise<bigint> {
  if (id === null || (await students.selectById(manager, ts, clock, id)) === null) {
    throw exception(DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS);
  }
  return id;
}

/**
 * validateDemo03StudentExists(List)：先 selectByIds（空集合时 MyBatis 生成 `IN ()`，按系统异常），查到的行数必须等于
 * 编号个数（重复编号、null 成员都会让行数不足）。
 */
export async function validateDemo03StudentListExists(
  students: Pick<Demo03StudentRepository, 'selectByIds'>,
  manager: EntityManager,
  ts: TenantScope,
  clock: ZoneClock,
  ids: LongList,
): Promise<void> {
  if (ids.empty) {
    throw new SystemError('Demo03StudentMapper#selectByIds 的编号集合为空（IN ()）');
  }
  const rows = await students.selectByIds(manager, ts, clock, ids.values);
  if (ids.hasNull || rows.length === 0 || rows.length !== ids.values.length) {
    throw exception(DemoErrorCodes.DEMO03_STUDENT_NOT_EXISTS);
  }
}
