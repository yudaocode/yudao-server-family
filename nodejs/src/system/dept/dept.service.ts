/**
 * 部门（DeptServiceImpl）。
 *
 * 与 Java 的差异：不实现 `dept_children_ids` 缓存（Java 用 Redis 缓存子部门编号，增删改时整体失效），每次查库
 * （与 Go、Rust 一致）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import type { DeptSaveReqVO } from './dept.dto.js';
import { type Dept, DEPT_PARENT_ID_ROOT, DeptRepository } from './dept.repository.js';

/** Java 遍历父子部门时的上限 Short.MAX_VALUE。 */
const MAX_DEPTH = 32767;

/** parentId 为 null 时按根部门处理。 */
function parentIdOf(req: DeptSaveReqVO): bigint {
  return req.parentId ?? DEPT_PARENT_ID_ROOT;
}

@Injectable()
export class DeptService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(DeptRepository) private readonly repository: DeptRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** DeptServiceImpl#createDept。 */
  async createDept(ts: TenantScope, ds: DataPermissionScope, operator: bigint | null, req: DeptSaveReqVO): Promise<bigint> {
    const parentId = parentIdOf(req);
    await this.validateParentDept(ts, ds, null, parentId);
    await this.validateDeptNameUnique(ts, ds, null, parentId, req.name ?? '');
    const values: Record<string, unknown> = {
      name: req.name,
      parent_id: parentId,
      sort: req.sort,
      status: req.status,
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'leader_user_id', req.leaderUserId);
    setIfNotNull(values, 'phone', req.phone);
    setIfNotNull(values, 'email', req.email);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, ts, values));
  }

  /** DeptServiceImpl#updateDept：只写非 null 的字段（updateById）。 */
  async updateDept(ts: TenantScope, ds: DataPermissionScope, operator: bigint | null, req: DeptSaveReqVO): Promise<void> {
    const parentId = parentIdOf(req);
    await this.validateDeptExists(ts, ds, req.id);
    await this.validateParentDept(ts, ds, req.id, parentId);
    await this.validateDeptNameUnique(ts, ds, req.id, parentId, req.name ?? '');
    if (req.id === null) {
      // Java updateById 的 id 为 null 时 MyBatis-Plus 不更新任何行
      return;
    }
    const values: Record<string, unknown> = {
      name: req.name,
      parent_id: parentId,
      sort: req.sort,
      status: req.status,
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'leader_user_id', req.leaderUserId);
    setIfNotNull(values, 'phone', req.phone);
    setIfNotNull(values, 'email', req.email);
    await this.repository.updateById(this.manager, ts, ds, req.id, values);
  }

  /** DeptServiceImpl#deleteDept。 */
  async deleteDept(ts: TenantScope, ds: DataPermissionScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validateDeptExists(ts, ds, id);
    if ((await this.repository.selectCountByParentId(this.manager, ts, ds, id)) > 0n) {
      throw exception(ErrorCodes.DEPT_EXITS_CHILDREN);
    }
    await this.repository.deleteByIds(this.manager, ts, ds, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /**
   * DeptServiceImpl#deleteDeptList：先按顺序校验每个部门在数据权限范围内（跨租户访问与关闭数据权限时跳过；null 成员
   * 只在全部数据权限时通过，否则报「部门(null)不在…」），再逐个检查子部门（null 按 parent_id = NULL 计数为 0），
   * 删除时 null 成员匹配不到行。
   */
  async deleteDeptList(ts: TenantScope, ds: DataPermissionScope, operator: bigint | null, list: LongList): Promise<void> {
    const before = list.beforeNull;
    for (const id of before) {
      if (!ds.allowsDept(id)) {
        throw exception(ErrorCodes.DEPT_NOT_IN_SCOPE, id);
      }
    }
    if (list.hasNull && !ds.allowsNullDept()) {
      throw exception(ErrorCodes.DEPT_NOT_IN_SCOPE, 'null');
    }
    for (const id of list.values.slice(before.length)) {
      if (!ds.allowsDept(id)) {
        throw exception(ErrorCodes.DEPT_NOT_IN_SCOPE, id);
      }
    }
    for (const id of list.values) {
      if ((await this.repository.selectCountByParentId(this.manager, ts, ds, id)) > 0n) {
        throw exception(ErrorCodes.DEPT_EXITS_CHILDREN);
      }
    }
    await this.repository.deleteByIds(this.manager, ts, ds, list.values, updateAudit(this.clock.format(new Date()), operator));
  }

  private async validateDeptExists(ts: TenantScope, ds: DataPermissionScope, id: bigint | null): Promise<void> {
    if (id === null) {
      return;
    }
    if ((await this.repository.selectById(this.manager, ts, ds, this.clock, id)) === null) {
      throw exception(ErrorCodes.DEPT_NOT_FOUND);
    }
  }

  /** DeptServiceImpl#validateParentDept：父部门存在，且不能是自己或自己的子部门。 */
  private async validateParentDept(ts: TenantScope, ds: DataPermissionScope, id: bigint | null, parentId: bigint): Promise<void> {
    if (parentId === DEPT_PARENT_ID_ROOT) {
      return;
    }
    if (id !== null && id === parentId) {
      throw exception(ErrorCodes.DEPT_PARENT_ERROR);
    }
    let parent = await this.repository.selectById(this.manager, ts, ds, this.clock, parentId);
    if (parent === null) {
      throw exception(ErrorCodes.DEPT_PARENT_NOT_EXITS);
    }
    if (id === null) {
      return;
    }
    for (let i = 0; i < MAX_DEPTH; i++) {
      const next: bigint = parent.parentId;
      if (next === id) {
        throw exception(ErrorCodes.DEPT_PARENT_IS_CHILD);
      }
      if (next === DEPT_PARENT_ID_ROOT) {
        break;
      }
      parent = await this.repository.selectById(this.manager, ts, ds, this.clock, next);
      if (parent === null) {
        break;
      }
    }
  }

  private async validateDeptNameUnique(
    ts: TenantScope,
    ds: DataPermissionScope,
    id: bigint | null,
    parentId: bigint,
    name: string,
  ): Promise<void> {
    const found = await this.repository.selectByParentIdAndName(this.manager, ts, ds, this.clock, parentId, name);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.DEPT_NAME_DUPLICATE);
    }
  }

  /** DeptServiceImpl#getDept。 */
  getDept(ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<Dept | null> {
    return this.repository.selectById(this.manager, ts, ds, this.clock, id);
  }

  /** DeptServiceImpl#getDeptList(reqVO)：按 sort 稳定排序（Array#sort 是稳定排序）。 */
  async getDeptList(ts: TenantScope, ds: DataPermissionScope, name: string | null, status: number | null): Promise<Dept[]> {
    const rows = await this.repository.selectList(this.manager, ts, ds, this.clock, name, status);
    return rows.sort((a, b) => a.sort - b.sort);
  }

  /** DeptService#getDeptMap。 */
  async getDeptMap(ts: TenantScope, ds: DataPermissionScope, ids: readonly bigint[], manager?: EntityManager): Promise<Map<bigint, Dept>> {
    const rows = await this.repository.selectByIds(manager ?? this.manager, ts, ds, this.clock, [...new Set(ids)]);
    return new Map(rows.map((row) => [row.id, row]));
  }

  /** DeptServiceImpl#getChildDeptList：逐层取子部门。 */
  async getChildDeptList(ts: TenantScope, ds: DataPermissionScope, ids: readonly bigint[]): Promise<Dept[]> {
    const children: Dept[] = [];
    let parentIds = [...ids];
    for (let i = 0; i < MAX_DEPTH; i++) {
      const rows = await this.repository.selectListByParentIds(this.manager, ts, ds, this.clock, parentIds);
      if (rows.length === 0) {
        break;
      }
      children.push(...rows);
      parentIds = rows.map((row) => row.id);
    }
    return children;
  }

  /** DeptServiceImpl#getChildDeptIdListFromCache（@DataPermission(enable = false)），不缓存。 */
  async getChildDeptIdListFromCache(ts: TenantScope, id: bigint): Promise<bigint[]> {
    const ignore = DataPermissionScope.ignore('DeptServiceImpl#getChildDeptIdListFromCache @DataPermission(enable = false)');
    return (await this.getChildDeptList(ts, ignore, [id])).map((dept) => dept.id);
  }

  /** DeptServiceImpl#validateDeptList：每个部门存在且开启。 */
  async validateDeptList(ts: TenantScope, ds: DataPermissionScope, ids: readonly bigint[], manager?: EntityManager): Promise<void> {
    if (ids.length === 0) {
      return;
    }
    const depts = await this.getDeptMap(ts, ds, ids, manager);
    for (const id of ids) {
      const found = depts.get(id);
      if (found === undefined) {
        throw exception(ErrorCodes.DEPT_NOT_FOUND);
      }
      if (found.status !== CommonStatus.ENABLE) {
        throw exception(ErrorCodes.DEPT_NOT_ENABLE, found.name);
      }
    }
  }
}
