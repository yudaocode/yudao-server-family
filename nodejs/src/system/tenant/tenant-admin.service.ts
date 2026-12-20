/**
 * 租户与租户套餐管理（TenantServiceImpl、TenantPackageServiceImpl 的管理部分）。两张表忽略租户。
 *
 * 一致性（与 Go 相同的增强，Java 默认隔离级别且不加锁）：
 * - 创建租户、租户换套餐对套餐行加共享锁（FOR SHARE），套餐改菜单对套餐行加排他锁（FOR UPDATE），角色菜单分配
 *   （PermissionService#assignRoleMenuInTenant）对租户行、套餐行加共享锁，几者串行，后提交的一方读到前一方的结果；
 * - 删除套餐（单个、批量）对套餐行加排他锁（批量按编号升序）后再计数引用并删除，与创建租户、换套餐串行；
 * - 修改租户、修改套餐、删除套餐用 READ COMMITTED，等锁后读到对方已提交的数据。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { readCommittedTransaction, transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/db/where.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { getLogger } from '../../framework/config/logger.js';
import { dispatchOperateLogs, type OperateLogRecord, type OperateLogRequest } from '../../framework/operatelog/operate-log.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { localDateTimeText } from '../../framework/web/json/json-decode.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { ROLE_CODE_TENANT_ADMIN, RoleType } from '../enums/index.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { OperateLogService } from '../logger/operate-log.service.js';
import { RoleSaveReqVO } from '../permission/permission.dto.js';
import { PermissionService } from '../permission/permission.service.js';
import { RoleService } from '../permission/role.service.js';
import { AdminUserService } from '../user/admin-user.service.js';
import { UserSaveReqVO } from '../user/user.dto.js';
import {
  joinWebsites,
  TenantAdminRepository,
  type TenantPackagePageQuery,
  type TenantPackageRow,
  type TenantPageQuery,
  type TenantRow,
} from './tenant-admin.repository.js';
import type { TenantPackageSaveReqVO, TenantSaveReqVO } from './tenant.dto.js';

const logger = getLogger('TenantAdminService');

/** TenantServiceImpl#createTenant 标注 @DataPermission(enable = false)。 */
const CREATE_IGNORE = DataPermissionScope.ignore('TenantServiceImpl#createTenant @DataPermission(enable = false)');

/** TenantDO.PACKAGE_ID_SYSTEM。 */
const PACKAGE_ID_SYSTEM = 0n;

const ROLE_NAME_TENANT_ADMIN = '租户管理员';

/** 套餐 menuIds 含 null 成员：Java 把 null 写进 JSON 列（`[null]`），这里与 Go 一样按系统异常拒绝、不写库。 */
function packageMenuIds(req: TenantPackageSaveReqVO): bigint[] {
  const menuIds = req.menuIds;
  if (menuIds === null) {
    throw new SystemError('menuIds 为 null');
  }
  if (menuIds.some((id) => id === null)) {
    throw new SystemError('套餐的 menuIds 含 null 成员');
  }
  return hashSetOrder(menuIds as bigint[]);
}

/**
 * 要授予租户管理员角色的套餐菜单。Java 写入的历史套餐可能含 null 成员：Java 的 assignRoleMenu 插入 menu_id 为 NULL 的
 * system_role_menu 行，违反 NOT NULL 整体回滚，这里不写库直接按系统异常。
 */
function grantableMenuIds(menuIds: ReadonlyArray<bigint | null> | null): bigint[] {
  if ((menuIds ?? []).includes(null)) {
    throw new SystemError('套餐的 menuIds 含 null 成员（system_role_menu.menu_id 不能为空）');
  }
  return (menuIds ?? []) as bigint[];
}

function sameList(left: ReadonlyArray<bigint | null> | null, right: readonly bigint[] | null): boolean {
  if (left === null || right === null) {
    return left === right;
  }
  return left.length === right.length && left.every((id, index) => id === right[index]);
}

function ascending(ids: readonly bigint[]): bigint[] {
  return [...new Set(ids)].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

@Injectable()
export class TenantAdminService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(TenantAdminRepository) private readonly repository: TenantAdminRepository,
    @Inject(RoleService) private readonly roles: RoleService,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(AdminUserService) private readonly users: AdminUserService,
    @Inject(OperateLogService) private readonly logs: OperateLogService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private now(): string {
    return this.clock.format(new Date());
  }

  // ---------- 租户 ----------

  /**
   * TenantServiceImpl#createTenant：一个事务里插入租户，在新租户里创建租户管理员角色（授予套餐菜单）与管理员账号并授角色，
   * 最后回写联系人；任一步失败全部回滚。提交后在新租户里写「创建角色」「创建用户」操作日志。请求里的 id 照写（BeanUtils.toBean）。
   */
  async createTenant(op: OperateLogRequest, req: TenantSaveReqVO): Promise<bigint> {
    const operator = op.userId;
    const [tenantId, records] = await transaction(this.dataSource, async (manager): Promise<[bigint, OperateLogRecord[]]> => {
      const name = req.name as string;
      await this.validTenantNameDuplicate(manager, name, null);
      await this.validTenantWebsiteDuplicate(manager, req.websites, null);
      const pkg = await this.validTenantPackage(manager, req.packageId as bigint);
      const values: Record<string, unknown> = {
        name,
        contact_name: req.contactName,
        status: req.status,
        package_id: req.packageId,
        expire_time: localDateTimeText(req.expireTime!, this.clock),
        account_count: req.accountCount,
        ...insertAudit(this.now(), operator),
      };
      putRequestedId(values, req.id);
      setIfNotNull(values, 'contact_mobile', req.contactMobile);
      if (req.websites !== null) {
        values.websites = joinWebsites(req.websites);
      }
      const id = insertedId(req.id, await this.repository.insertTenant(manager, values));
      const scope = TenantScope.of(id);
      const collected: OperateLogRecord[] = [];
      // createRole
      const role = Object.assign(new RoleSaveReqVO(), {
        id: null,
        name: ROLE_NAME_TENANT_ADMIN,
        code: ROLE_CODE_TENANT_ADMIN,
        sort: 0,
        status: null,
        remark: '系统自动生成',
      });
      const [roleId, roleRecord] = await this.roles.createRole(manager, scope, operator, role, RoleType.SYSTEM);
      collected.push(roleRecord);
      await this.permissions.assignRoleMenu(manager, scope, operator, roleId, grantableMenuIds(pkg.menuIds));
      // createUser（TenantConvert#convert02）
      const user = Object.assign(new UserSaveReqVO(), {
        id: null,
        username: req.username,
        nickname: req.contactName,
        remark: null,
        deptId: null,
        postIds: null,
        email: null,
        mobile: req.contactMobile,
        sex: null,
        avatar: null,
        password: req.password,
      });
      const [userId, userRecord] = await this.users.createUser(manager, scope, CREATE_IGNORE, operator, user);
      if (userRecord !== null) {
        collected.push(userRecord);
      }
      await this.permissions.assignUserRole(manager, scope, operator, userId, [roleId]);
      await this.repository.updateTenantById(manager, id, { contact_user_id: userId, ...updateAudit(this.now(), operator) });
      return [id, collected];
    });
    await dispatchOperateLogs(this.logs, tenantId, op, ...records);
    return tenantId;
  }

  /**
   * TenantServiceImpl#updateTenant：只写非 null 的字段；套餐变化时同一事务里按新套餐调整该租户各角色的菜单。
   * READ COMMITTED：先锁租户行（FOR UPDATE），再按编号升序对原套餐、新套餐行加共享锁。
   */
  updateTenant(operator: bigint | null, req: TenantSaveReqVO): Promise<void> {
    return readCommittedTransaction(this.dataSource, async (manager) => {
      const old = await this.validateUpdateTenant(manager, req.id, true);
      await this.validTenantNameDuplicate(manager, req.name as string, old.id);
      await this.validTenantWebsiteDuplicate(manager, req.websites, old.id);
      const packageId = req.packageId as bigint;
      const pkg = await this.lockPackagesForUpdate(manager, old.packageId, packageId);
      const values: Record<string, unknown> = {
        name: req.name,
        contact_name: req.contactName,
        status: req.status,
        package_id: packageId,
        expire_time: localDateTimeText(req.expireTime!, this.clock),
        account_count: req.accountCount,
        ...updateAudit(this.now(), operator),
      };
      setIfNotNull(values, 'contact_mobile', req.contactMobile);
      if (req.websites !== null) {
        values.websites = joinWebsites(req.websites);
      }
      await this.repository.updateTenantById(manager, old.id, values);
      if (old.packageId !== packageId) {
        await this.updateTenantRoleMenu(manager, operator, old.id, pkg.menuIds ?? []);
      }
    });
  }

  /**
   * TenantServiceImpl#updateTenantRoleMenu：租户管理员角色的菜单改为套餐菜单，其它角色取与套餐菜单的交集（历史套餐的
   * null 成员不匹配任何菜单；授予租户管理员时含 null 按系统异常，见 grantableMenuIds）。
   */
  private async updateTenantRoleMenu(
    manager: EntityManager,
    operator: bigint | null,
    tenantId: bigint,
    menuIds: ReadonlyArray<bigint | null>,
  ): Promise<void> {
    const scope = TenantScope.of(tenantId);
    for (const role of await this.roles.getAllRoles(scope, manager)) {
      if (role.code === ROLE_CODE_TENANT_ADMIN) {
        await this.permissions.assignRoleMenu(manager, scope, operator, role.id, grantableMenuIds(menuIds));
        logger.info({ roleId: String(role.id), tenantId: String(tenantId) }, '租户管理员的菜单改为套餐菜单');
        continue;
      }
      const current = await this.permissions.getRoleMenuIds(scope, role.id, manager);
      const kept = current.filter((id) => menuIds.includes(id));
      await this.permissions.assignRoleMenu(manager, scope, operator, role.id, kept);
      logger.info({ roleId: String(role.id), tenantId: String(tenantId) }, '角色的菜单与套餐取交集');
    }
  }

  /** TenantServiceImpl#deleteTenant：deleteById 填充 updater、update_time。 */
  async deleteTenant(operator: bigint | null, id: bigint): Promise<void> {
    const manager = this.dataSource.manager;
    await this.validateUpdateTenant(manager, id, false);
    await this.repository.deleteTenantsByIds(manager, [id], updateAudit(this.now(), operator));
  }

  /** TenantServiceImpl#deleteTenantList：按顺序校验，null 成员报「租户不存在」（selectById(null) 为 null）；deleteByIds 填充审计列。 */
  async deleteTenantList(operator: bigint | null, ids: LongList): Promise<void> {
    const manager = this.dataSource.manager;
    for (const id of ids.beforeNull) {
      await this.validateUpdateTenant(manager, id, false);
    }
    if (ids.hasNull) {
      throw exception(ErrorCodes.TENANT_NOT_EXISTS);
    }
    await this.repository.deleteTenantsByIds(manager, ids.values, updateAudit(this.now(), operator));
  }

  /** TenantServiceImpl#validateUpdateTenant：存在且不是系统租户；lock 时对租户行加排他锁（事务里调用）。 */
  private async validateUpdateTenant(manager: EntityManager, id: bigint | null, lock: boolean): Promise<TenantRow> {
    if (id === null) {
      throw exception(ErrorCodes.TENANT_NOT_EXISTS);
    }
    const found = await this.repository.selectTenantById(manager, this.clock, id, lock ? 'update' : 'none');
    if (found === null) {
      throw exception(ErrorCodes.TENANT_NOT_EXISTS);
    }
    if (found.packageId === PACKAGE_ID_SYSTEM) {
      throw exception(ErrorCodes.TENANT_CAN_NOT_UPDATE_SYSTEM);
    }
    return found;
  }

  private async validTenantNameDuplicate(manager: EntityManager, name: string, id: bigint | null): Promise<void> {
    const found = await this.repository.selectTenantByName(manager, this.clock, name);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.TENANT_NAME_DUPLICATE, name);
    }
  }

  /** TenantServiceImpl#validTenantWebsiteDuplicate：逐个域名查找（null 成员匹配不到），排除自身后仍有即重复。 */
  private async validTenantWebsiteDuplicate(manager: EntityManager, websites: ReadonlyArray<string | null> | null, excludeId: bigint | null): Promise<void> {
    for (const website of websites ?? []) {
      const rows = (await this.repository.selectTenantsByWebsite(manager, this.clock, website)).filter((row) => row.id !== excludeId);
      if (rows.length > 0) {
        throw exception(ErrorCodes.TENANT_WEBSITE_DUPLICATE, website ?? 'null');
      }
    }
  }

  /** TenantServiceImpl#getTenant。 */
  getTenant(id: bigint): Promise<TenantRow | null> {
    return this.repository.selectTenantById(this.dataSource.manager, this.clock, id);
  }

  /** TenantServiceImpl#getTenantPage。 */
  getTenantPage(req: TenantPageQuery): Promise<PageResult<TenantRow>> {
    return this.repository.selectTenantPage(this.dataSource.manager, this.clock, req);
  }

  // ---------- 租户套餐 ----------

  /** TenantPackageServiceImpl#getTenantPackage。 */
  getTenantPackage(id: bigint): Promise<TenantPackageRow | null> {
    return this.repository.selectPackageById(this.dataSource.manager, this.clock, id);
  }

  /** TenantPackageServiceImpl#validTenantPackage：存在且开启；在调用方事务里对套餐行加共享锁。 */
  private async validTenantPackage(manager: EntityManager, id: bigint): Promise<TenantPackageRow> {
    const found = await this.repository.selectPackageById(manager, this.clock, id, 'share');
    if (found === null) {
      throw exception(ErrorCodes.TENANT_PACKAGE_NOT_EXISTS);
    }
    if (found.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.TENANT_PACKAGE_DISABLE, found.name);
    }
    return found;
  }

  /**
   * 修改租户时的套餐锁：校验并共享锁新套餐；套餐变化时原套餐也加共享锁（不校验状态，允许从禁用的套餐迁出），两行按编号升序加锁。
   */
  private async lockPackagesForUpdate(manager: EntityManager, oldId: bigint, newId: bigint): Promise<TenantPackageRow> {
    if (oldId < newId) {
      await this.repository.selectPackageById(manager, this.clock, oldId, 'share');
    }
    const pkg = await this.validTenantPackage(manager, newId);
    if (oldId > newId) {
      await this.repository.selectPackageById(manager, this.clock, oldId, 'share');
    }
    return pkg;
  }

  /** TenantPackageServiceImpl#createTenantPackage：请求里的 id 照写（BeanUtils.toBean）。 */
  async createTenantPackage(operator: bigint | null, req: TenantPackageSaveReqVO): Promise<bigint> {
    const menuIds = packageMenuIds(req);
    const manager = this.dataSource.manager;
    const name = req.name as string;
    await this.validatePackageNameUnique(manager, null, name);
    const values: Record<string, unknown> = {
      name,
      status: req.status,
      menu_ids: `[${menuIds.join(',')}]`,
      ...insertAudit(this.now(), operator),
    };
    putRequestedId(values, req.id);
    setIfNotNull(values, 'remark', req.remark);
    return insertedId(req.id, await this.repository.insertPackage(manager, values));
  }

  /**
   * TenantPackageServiceImpl#updateTenantPackage：菜单（按 HashSet 遍历顺序逐个比较，CollUtil.isEqualList）变化时，同一事务里
   * 调整使用该套餐的每个租户的角色菜单。READ COMMITTED，先锁套餐行（FOR UPDATE）。
   */
  updateTenantPackage(operator: bigint | null, req: TenantPackageSaveReqVO): Promise<void> {
    const menuIds = packageMenuIds(req);
    return readCommittedTransaction(this.dataSource, async (manager) => {
      if (req.id === null) {
        throw exception(ErrorCodes.TENANT_PACKAGE_NOT_EXISTS);
      }
      const old = await this.repository.selectPackageById(manager, this.clock, req.id, 'update');
      if (old === null) {
        throw exception(ErrorCodes.TENANT_PACKAGE_NOT_EXISTS);
      }
      await this.validatePackageNameUnique(manager, old.id, req.name as string);
      const values: Record<string, unknown> = {
        name: req.name,
        status: req.status,
        menu_ids: `[${menuIds.join(',')}]`,
        ...updateAudit(this.now(), operator),
      };
      setIfNotNull(values, 'remark', req.remark);
      await this.repository.updatePackageById(manager, old.id, values);
      if (sameList(old.menuIds, menuIds)) {
        return;
      }
      for (const tenant of await this.repository.selectTenantsByPackageId(manager, this.clock, old.id)) {
        await this.updateTenantRoleMenu(manager, operator, tenant.id, menuIds);
      }
    });
  }

  /**
   * TenantPackageServiceImpl#deleteTenantPackage：deleteById 填充 updater、update_time。
   *
   * 一致性（增强，Java 先计数后删除、不加锁）：READ COMMITTED 事务里先对套餐行加排他锁，再计数引用的租户并删除。创建租户、
   * 租户换套餐对套餐行持共享锁直到提交，因此删除要么等它们提交后计数到新引用（「套餐使用中」），要么先删除、它们随后读到
   * 套餐不存在；不会留下引用已删除套餐的租户。
   */
  deleteTenantPackage(operator: bigint | null, id: bigint): Promise<void> {
    return readCommittedTransaction(this.dataSource, async (manager) => {
      if ((await this.repository.selectPackageById(manager, this.clock, id, 'update')) === null) {
        throw exception(ErrorCodes.TENANT_PACKAGE_NOT_EXISTS);
      }
      if ((await this.repository.countTenantsByPackageId(manager, id)) > 0) {
        throw exception(ErrorCodes.TENANT_PACKAGE_USED);
      }
      await this.repository.deletePackagesByIds(manager, [id], updateAudit(this.now(), operator));
    });
  }

  /**
   * TenantPackageServiceImpl#deleteTenantPackageList：不校验是否存在；按请求顺序检查引用，null 成员按 package_id = NULL
   * 计数为 0；deleteByIds 填充审计列。锁的做法同单个删除：先按编号升序对存在的套餐行加排他锁（升序避免与其它批量删除死锁）。
   */
  deleteTenantPackageList(operator: bigint | null, ids: LongList): Promise<void> {
    return readCommittedTransaction(this.dataSource, async (manager) => {
      for (const id of ascending(ids.values)) {
        await this.repository.selectPackageById(manager, this.clock, id, 'update');
      }
      for (const id of ids.values) {
        if ((await this.repository.countTenantsByPackageId(manager, id)) > 0) {
          throw exception(ErrorCodes.TENANT_PACKAGE_USED);
        }
      }
      await this.repository.deletePackagesByIds(manager, ids.values, updateAudit(this.now(), operator));
    });
  }

  /** TenantPackageServiceImpl#validateTenantPackageNameUnique：名字为空白时不校验；selectByName 匹配多行时按系统异常。 */
  private async validatePackageNameUnique(manager: EntityManager, id: bigint | null, name: string): Promise<void> {
    if (isBlank(name)) {
      return;
    }
    const found = await this.repository.selectPackageByName(manager, this.clock, name);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.TENANT_PACKAGE_NAME_DUPLICATE);
    }
  }

  /** TenantPackageServiceImpl#getTenantPackagePage。 */
  getTenantPackagePage(req: TenantPackagePageQuery): Promise<PageResult<TenantPackageRow>> {
    return this.repository.selectPackagePage(this.dataSource.manager, this.clock, req);
  }

  /** TenantPackageServiceImpl#getTenantPackageListByStatus。 */
  getTenantPackageListByStatus(status: number): Promise<TenantPackageRow[]> {
    return this.repository.selectPackagesByStatus(this.dataSource.manager, this.clock, status);
  }
}
