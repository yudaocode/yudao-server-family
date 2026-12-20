/**
 * 角色管理（RoleServiceImpl）。创建、更新、删除角色在事务提交后写操作日志（@LogRecord），批量删除没有操作日志。
 *
 * 与 Java 的差异：不缓存角色（Java @Cacheable role），每次查库。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import {
  dispatchOperateLogs,
  OperateLogDiff,
  type OperateLogRecord,
  type OperateLogRequest,
} from '../../framework/operatelog/operate-log.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { DataScope, LogRecordType, ROLE_CODE_SUPER_ADMIN, RoleType } from '../enums/index.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { OperateLogService } from '../logger/operate-log.service.js';
import { type RoleSaveReqVO } from './role.dto.js';
import { PermissionService } from '../grant/permission.service.js';
import { type RolePageQuery, RoleRepository, type RoleRow } from './role.repository.js';

function text(value: number | null): string | null {
  return value === null ? null : String(value);
}

@Injectable()
export class RoleService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(RoleRepository) private readonly repository: RoleRepository,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(OperateLogService) private readonly logs: OperateLogService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private now(): string {
    return this.clock.format(new Date());
  }

  /** RoleServiceImpl#getRole（也作 getRoleFromCache，不缓存）。 */
  getRole(ts: TenantScope, id: bigint, manager?: EntityManager): Promise<RoleRow | null> {
    return this.repository.selectFirst(manager ?? this.dataSource.manager, ts, this.clock, 'id', id);
  }

  /** RoleController#createRole：独立事务创建自定义角色，提交后写「创建角色」操作日志。 */
  async createAdminRole(op: OperateLogRequest, ts: TenantScope, req: RoleSaveReqVO): Promise<bigint> {
    const [id, record] = await transaction(this.dataSource, (manager) => this.createRole(manager, ts, op.userId, req, null));
    await dispatchOperateLogs(this.logs, ts.id, op, record);
    return id;
  }

  /**
   * RoleServiceImpl#createRole：在调用方事务里插入角色，返回编号与「创建角色」操作日志。roleType 为 null 时为自定义角色；
   * status 为 null 时为开启；数据范围固定为全部。
   */
  async createRole(
    manager: EntityManager,
    ts: TenantScope,
    operator: bigint | null,
    req: RoleSaveReqVO,
    roleType: number | null,
  ): Promise<[bigint, OperateLogRecord]> {
    const name = req.name ?? '';
    const code = req.code ?? '';
    await this.validateRoleDuplicate(manager, ts, name, code, null);
    const values: Record<string, unknown> = {
      name,
      code,
      sort: req.sort ?? 0,
      status: req.status ?? CommonStatus.ENABLE,
      type: roleType ?? RoleType.CUSTOM,
      data_scope: DataScope.ALL,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    const id = insertedId(req.id, await this.repository.insert(manager, ts, values));
    return [id, { type: LogRecordType.ROLE, subType: '创建角色', bizId: id, action: `创建了角色【${name}】` }];
  }

  /** RoleServiceImpl#updateRole：只写非 null 的字段；操作日志的角色名取修改前的值，差异比较修改前的角色与请求。 */
  async updateRole(op: OperateLogRequest, ts: TenantScope, req: RoleSaveReqVO): Promise<void> {
    const record = await transaction(this.dataSource, async (manager): Promise<OperateLogRecord> => {
      const old = await this.validateRoleForUpdate(manager, ts, req.id);
      await this.validateRoleDuplicate(manager, ts, req.name ?? '', req.code ?? '', req.id);
      const values: Record<string, unknown> = { ...updateAudit(this.now(), op.userId) };
      setIfNotNull(values, 'name', req.name);
      setIfNotNull(values, 'code', req.code);
      setIfNotNull(values, 'sort', req.sort);
      setIfNotNull(values, 'status', req.status);
      setIfNotNull(values, 'remark', req.remark);
      await this.repository.updateById(manager, ts, old.id, values);
      const diff = new OperateLogDiff()
        .scalar('name', '角色名称', old.name, req.name)
        .scalar('code', '角色标志', old.code, req.code)
        .scalar('sort', '显示顺序', text(old.sort), text(req.sort))
        .scalar('status', '状态', text(old.status), text(req.status))
        .scalar('remark', '备注', old.remark, req.remark);
      return { type: LogRecordType.ROLE, subType: '更新角色', bizId: old.id, action: `更新了角色【${old.name}】: ${diff.toString()}` };
    });
    await dispatchOperateLogs(this.logs, ts.id, op, record);
  }

  /** RoleServiceImpl#updateRoleDataScope：deptIds 为 null（JSON 显式 null）时不改该列；含 null 成员按系统异常。 */
  async updateRoleDataScope(
    operator: bigint | null,
    ts: TenantScope,
    id: bigint,
    dataScope: number,
    deptIds: ReadonlyArray<bigint | null> | null,
  ): Promise<void> {
    await this.validateRoleForUpdate(this.dataSource.manager, ts, id);
    const values: Record<string, unknown> = { data_scope: dataScope, ...updateAudit(this.now(), operator) };
    if (deptIds !== null) {
      if (deptIds.some((deptId) => deptId === null)) {
        // Java 会把 null 存进 JSON 列；这里不保存 null 成员（与 Go 相同），按系统异常拒绝
        throw new SystemError('dataScopeDeptIds 含 null 成员');
      }
      // JsonLongSetTypeHandler：Jackson 按 HashSet 的遍历顺序写 JSON 数组
      values.data_scope_dept_ids = `[${hashSetOrder(deptIds as bigint[]).map(String).join(',')}]`;
    }
    await this.repository.updateById(this.dataSource.manager, ts, id, values);
  }

  /** RoleServiceImpl#deleteRole：同一事务里删除角色及其用户、菜单授权，提交后写「删除角色」操作日志。 */
  async deleteRole(op: OperateLogRequest, ts: TenantScope, id: bigint): Promise<void> {
    const record = await transaction(this.dataSource, async (manager): Promise<OperateLogRecord> => {
      const role = await this.validateRoleForUpdate(manager, ts, id);
      await this.repository.deleteByIds(manager, ts, [id], updateAudit(this.now(), op.userId));
      await this.permissions.processRoleDeleted(manager, ts, id);
      return { type: LogRecordType.ROLE, subType: '删除角色', bizId: id, action: `删除了角色【${role.name}】` };
    });
    await dispatchOperateLogs(this.logs, ts.id, op, record);
  }

  /** RoleServiceImpl#deleteRoleList：没有操作日志；按顺序校验，遇到 null 成员报「角色不存在」。 */
  async deleteRoleList(operator: bigint | null, ts: TenantScope, list: LongList): Promise<void> {
    await transaction(this.dataSource, async (manager) => {
      for (const id of list.beforeNull) {
        await this.validateRoleForUpdate(manager, ts, id);
      }
      if (list.hasNull) {
        throw exception(ErrorCodes.ROLE_NOT_EXISTS);
      }
      await this.repository.deleteByIds(manager, ts, list.values, updateAudit(this.now(), operator));
      for (const id of list.values) {
        await this.permissions.processRoleDeleted(manager, ts, id);
      }
    });
  }

  /** RoleServiceImpl#validateRoleDuplicate。 */
  private async validateRoleDuplicate(manager: EntityManager, ts: TenantScope, name: string, code: string, id: bigint | null): Promise<void> {
    if (code === ROLE_CODE_SUPER_ADMIN) {
      throw exception(ErrorCodes.ROLE_ADMIN_CODE_ERROR, code);
    }
    const byName = await this.repository.selectFirst(manager, ts, this.clock, 'name', name);
    if (byName !== null && (id === null || byName.id !== id)) {
      throw exception(ErrorCodes.ROLE_NAME_DUPLICATE, name);
    }
    if (code.trim() === '') {
      return;
    }
    const byCode = await this.repository.selectFirst(manager, ts, this.clock, 'code', code);
    if (byCode !== null && (id === null || byCode.id !== id)) {
      throw exception(ErrorCodes.ROLE_CODE_DUPLICATE, code);
    }
  }

  /** RoleServiceImpl#validateRoleForUpdate：存在且不是系统内置角色。 */
  private async validateRoleForUpdate(manager: EntityManager, ts: TenantScope, id: bigint | null): Promise<RoleRow> {
    const role = id === null ? null : await this.getRole(ts, id, manager);
    if (role === null) {
      throw exception(ErrorCodes.ROLE_NOT_EXISTS);
    }
    if (role.type === RoleType.SYSTEM) {
      throw exception(ErrorCodes.ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE);
    }
    return role;
  }

  /** RoleMapper#selectPage。 */
  getRolePage(ts: TenantScope, req: RolePageQuery): Promise<PageResult<RoleRow>> {
    return this.repository.selectPage(this.dataSource.manager, ts, this.clock, req);
  }

  /** 开启的角色，按 sort 稳定排序（RoleController#getSimpleRoleList）。 */
  async getSimpleRoleList(ts: TenantScope): Promise<RoleRow[]> {
    const rows = await this.repository.selectAll(this.dataSource.manager, ts, this.clock, CommonStatus.ENABLE);
    return rows.sort((a, b) => a.sort - b.sort);
  }

  /** RoleServiceImpl#getRoleList()：租户内全部角色。 */
  getAllRoles(ts: TenantScope, manager?: EntityManager): Promise<RoleRow[]> {
    return this.repository.selectAll(manager ?? this.dataSource.manager, ts, this.clock, null);
  }

  /** RoleServiceImpl#getRoleListFromCache(ids)：按 ids 的顺序，跳过不存在的角色（不看状态）。 */
  async getRolesByIds(ts: TenantScope, ids: readonly bigint[], manager?: EntityManager): Promise<RoleRow[]> {
    const rows = await this.repository.selectByIds(manager ?? this.dataSource.manager, ts, this.clock, ids);
    const byId = new Map(rows.map((row) => [row.id, row]));
    return ids.flatMap((id) => {
      const role = byId.get(id);
      return role === undefined ? [] : [role];
    });
  }

  /** RoleServiceImpl#validateRoleList：每个角色存在且开启。 */
  async validateRoleList(ts: TenantScope, ids: readonly bigint[], manager?: EntityManager): Promise<void> {
    if (ids.length === 0) {
      return;
    }
    const roles = new Map((await this.repository.selectByIds(manager ?? this.dataSource.manager, ts, this.clock, ids)).map((r) => [r.id, r]));
    for (const id of ids) {
      const role = roles.get(id);
      if (role === undefined) {
        throw exception(ErrorCodes.ROLE_NOT_EXISTS);
      }
      if (role.status !== CommonStatus.ENABLE) {
        throw exception(ErrorCodes.ROLE_IS_DISABLE, role.name);
      }
    }
  }
}
