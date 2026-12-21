/**
 * 用户导入（AdminUserServiceImpl#importUserList，UserController#importExcel 的业务部分）。
 *
 * 校验顺序与失败原因照 Java：导入数据为空 → 初始密码未配置 → 逐行 ① 按 UserSaveReqVO 校验字段（密码取初始密码，失败原因为
 * `字段: 文案` 以 `, ` 连接；用户名为空白时 key 是「第 N 行」）② 手机、邮箱唯一与部门可用（`validateUserForCreateOrUpdate`
 * 传入的 username、postIds 为 null，忽略数据权限）③ 按用户名（受数据权限约束）查已有用户：不存在则插入，存在且不支持更新记
 * 「用户账号已经存在」，支持更新时先校验禁用的不是管理员，再更新非空字段。整体在一个 READ COMMITTED 事务里，禁用的用户在事务内
 * 吊销令牌，提交后清缓存。没有操作日志，不检查租户账号额度（Java 现状）。
 *
 * 与 Java 的差异（同 Go）：数据权限范围外已有同名账号时，Java 按「不存在」插入重复账号，这里记为「用户账号已经存在」。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { CommonStatus } from '../../framework/common/enums/common-status.js';
import {
  type ErrorCode,
  exception,
  ServiceException,
  SystemError,
} from '../../framework/common/exception/service-exception.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { JavaValue } from '../../framework/common/util/json/json-value.js';
import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { insertAudit, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { readCommittedTransaction } from '../../framework/db/database.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { dtoFields } from '../../framework/web/binding/dto.js';
import { ConfigApi } from '../../infra/api/config.api.js';
import { DeptService } from '../dept/dept.service.js';
import { ROLE_CODE_SUPER_ADMIN, ROLE_CODE_TENANT_ADMIN } from '../enums/index.js';
import { ErrorCodes } from '../enums/error-code.js';
import { PermissionService } from '../grant/permission.service.js';
import { OAuth2TokenService } from '../oauth2/oauth2-token.service.js';
import { RoleService } from '../role/role.service.js';
import { AdminUserRepository } from './admin-user.repository.js';
import { encodePassword } from './admin-user.service.js';
import { UserSaveReqVO } from './user.dto.js';
import type { UserImportExcelVO } from './user.excel.js';

/** ErrorCodeConstants 里导入用到、`system/enums/error-code.ts` 尚未登记的两项（Java 9be291b8）。 */
export const UserImportErrorCodes = {
  USER_IMPORT_LIST_IS_EMPTY: { code: 1_002_003_004, msg: '导入用户数据不能为空！' },
  USER_IMPORT_INIT_PASSWORD: { code: 1_002_003_009, msg: '初始密码不能为空' },
} as const satisfies Record<string, ErrorCode>;

/** AdminUserServiceImpl.USER_INIT_PASSWORD_KEY。 */
export const USER_INIT_PASSWORD_KEY = 'system.user.init-password';

/** validateUserForCreateOrUpdate 用 DataPermissionUtils.executeIgnore 包裹。 */
const VALIDATE_IGNORE = DataPermissionScope.ignore('AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore');

/** UserImportRespVO（字段顺序同 Java）。failureUsernames 是 LinkedHashMap：按首次出现的顺序输出，同名再次失败时覆盖原因、位置不变。 */
export interface UserImportRespVO {
  createUsernames: string[];
  updateUsernames: string[];
  /** `Map<String, String>`，用 JavaValue 保持插入顺序（纯数字的用户名在对象里会被重排）；控制器用 `sendSuccessJson` 写出。 */
  failureUsernames: JavaValue;
}

/**
 * `ValidationUtils.validate(UserSaveReqVO)` 的 `ConstraintViolationException#getMessage`：每条违规写成 `字段: 文案`，用 `, ` 连接；
 * 全部通过时为空串。字段按声明顺序、同字段按规则的书写顺序（Java 为 HashSet 顺序，不确定）。不含 @AssertTrue：导入时密码取
 * 初始密码、编号为空，`isPasswordValid` 只在初始密码为空时不通过，而那在前面已经拒绝。
 */
export function userSaveViolations(instance: UserSaveReqVO): string {
  const parts: string[] = [];
  for (const field of dtoFields(UserSaveReqVO)) {
    const value = (instance as unknown as Record<string, unknown>)[field.name];
    for (const rule of field.rules) {
      if (!rule.test(value)) {
        parts.push(`${field.name}: ${rule.message}`);
      }
    }
  }
  return parts.join(', ');
}

/** BeanUtils.toBean(importUser, UserSaveReqVO.class).setPassword(initPassword)。 */
function saveReqOf(row: UserImportExcelVO, initPassword: string): UserSaveReqVO {
  const req = new UserSaveReqVO();
  req.id = null;
  req.username = row.username;
  req.nickname = row.nickname;
  req.remark = null;
  req.deptId = row.deptId;
  req.postIds = null;
  req.email = row.email;
  req.mobile = row.mobile;
  req.sex = row.sex;
  req.avatar = null;
  req.password = initPassword;
  return req;
}

function serviceMessage(error: unknown): string | null {
  return error instanceof ServiceException ? error.message : null;
}

@Injectable()
export class UserImportService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(AdminUserRepository) private readonly repository: AdminUserRepository,
    @Inject(DeptService) private readonly depts: DeptService,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(RoleService) private readonly roles: RoleService,
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(ConfigApi) private readonly configs: ConfigApi,
  ) {}

  /**
   * `importUserList(importUsers, isUpdateSupport)`。`operator` 是当前登录用户（写 creator、updater 与令牌吊销的 updater）。
   * 业务校验失败记入返回值；写库等其它错误整体回滚并抛出。
   */
  async importUserList(
    operator: bigint | null,
    ts: TenantScope,
    ds: DataPermissionScope,
    rows: readonly UserImportExcelVO[],
    updateSupport: boolean,
  ): Promise<UserImportRespVO> {
    // 1.1 参数校验
    if (rows.length === 0) {
      throw exception(UserImportErrorCodes.USER_IMPORT_LIST_IS_EMPTY);
    }
    // 1.2 初始化密码不能为空（在事务之前读取：参数配置另取连接，连接池为 1 时放在事务里会互相等待；READ_COMMITTED 下 Java 读到的同样是当时已提交的值）
    const initPassword = await this.configs.getConfigValueByKey(USER_INIT_PASSWORD_KEY);
    if (initPassword === null || initPassword === '') {
      throw exception(UserImportErrorCodes.USER_IMPORT_INIT_PASSWORD);
    }
    const resp = { createUsernames: [] as string[], updateUsernames: [] as string[], failures: new Map<string, string>() };
    const revoked = await readCommittedTransaction(this.dataSource, async (manager): Promise<string[]> => {
      const disabled = new Set<bigint>();
      for (const [i, row] of rows.entries()) {
        await this.importUser(manager, operator, ts, ds, row, i + 1, initPassword, updateSupport, resp, disabled);
      }
      return disabled.size === 0 ? [] : this.tokens.removeAdminUserTokens(manager, ts, [...disabled], operator);
    });
    await this.tokens.uncacheAfterCommit(revoked);
    return {
      createUsernames: resp.createUsernames,
      updateUsernames: resp.updateUsernames,
      failureUsernames: JavaValue.object(new Map([...resp.failures].map(([key, reason]) => [key, JavaValue.string(reason)]))),
    };
  }

  private async importUser(
    manager: EntityManager,
    operator: bigint | null,
    ts: TenantScope,
    ds: DataPermissionScope,
    row: UserImportExcelVO,
    index: number,
    initPassword: string,
    updateSupport: boolean,
    resp: { createUsernames: string[]; updateUsernames: string[]; failures: Map<string, string> },
    disabled: Set<bigint>,
  ): Promise<void> {
    // 2.1.1 校验字段是否符合要求
    const violations = userSaveViolations(saveReqOf(row, initPassword));
    if (violations !== '') {
      const key = isBlank(row.username) ? `第 ${index} 行` : (row.username as string);
      resp.failures.set(key, violations);
      return;
    }
    const username = row.username as string; // 校验通过时非空白
    // 2.1.2 校验，判断是否有不符合的原因
    try {
      await this.validateMobileEmailDept(manager, ts, row);
    } catch (error) {
      const message = serviceMessage(error);
      if (message === null) {
        throw error;
      }
      resp.failures.set(username, message);
      return;
    }
    // 2.2.1 判断如果不存在，在进行插入（selectByUsername 受数据权限约束）
    const exist = await this.repository.selectFirst(manager, ts, ds, this.clock, 'username', username);
    if (exist === null) {
      if ((await this.repository.selectFirst(manager, ts, VALIDATE_IGNORE, this.clock, 'username', username)) !== null) {
        resp.failures.set(username, ErrorCodes.USER_USERNAME_EXISTS.msg);
        return;
      }
      await this.insertUser(manager, operator, ts, row, username, initPassword);
      resp.createUsernames.push(username);
      return;
    }
    // 2.2.2 如果存在，判断是否允许更新
    if (!updateSupport) {
      resp.failures.set(username, ErrorCodes.USER_USERNAME_EXISTS.msg);
      return;
    }
    // 2.2.3 校验管理员不能禁用
    const disable = row.status === CommonStatus.DISABLE;
    if (disable) {
      try {
        await this.validateUserNotAdmin(manager, ts, exist.id, ErrorCodes.USER_ADMIN_NOT_ALLOW_DISABLE);
      } catch (error) {
        const message = serviceMessage(error);
        if (message === null) {
          throw error;
        }
        resp.failures.set(username, message);
        return;
      }
    }
    // 2.2.4 更新用户：只写非 null 的字段（updateById）
    const matched = await this.repository.lockById(manager, ts, ds, exist.id);
    const values: Record<string, unknown> = { ...updateAudit(this.now(), operator) };
    setIfNotNull(values, 'username', row.username);
    setIfNotNull(values, 'nickname', row.nickname);
    setIfNotNull(values, 'dept_id', row.deptId);
    setIfNotNull(values, 'email', row.email);
    setIfNotNull(values, 'mobile', row.mobile);
    setIfNotNull(values, 'sex', row.sex);
    setIfNotNull(values, 'status', row.status);
    await this.repository.updateById(manager, ts, ds, exist.id, values);
    if (matched && disable) {
      disabled.add(exist.id);
    }
    resp.updateUsernames.push(username);
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  /** validateUserForCreateOrUpdate(null, null, mobile, email, deptId, null)：手机、邮箱唯一，部门存在且启用；忽略数据权限。 */
  private async validateMobileEmailDept(manager: EntityManager, ts: TenantScope, row: UserImportExcelVO): Promise<void> {
    await this.validateUnique(manager, ts, 'mobile', row.mobile, ErrorCodes.USER_MOBILE_EXISTS);
    await this.validateUnique(manager, ts, 'email', row.email, ErrorCodes.USER_EMAIL_EXISTS);
    if (row.deptId !== null) {
      await this.depts.validateDeptList(ts, VALIDATE_IGNORE, [row.deptId], manager);
    }
  }

  /** validateMobileUnique、validateEmailUnique：空白值跳过（StrUtil.isBlank）；新增时已有同值即冲突。 */
  private async validateUnique(
    manager: EntityManager,
    ts: TenantScope,
    column: 'mobile' | 'email',
    value: string | null,
    code: ErrorCode,
  ): Promise<void> {
    if (value === null || isBlank(value)) {
      return;
    }
    if ((await this.repository.selectFirst(manager, ts, VALIDATE_IGNORE, this.clock, column, value)) !== null) {
      throw exception(code);
    }
  }

  /** validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。 */
  private async validateUserNotAdmin(manager: EntityManager, ts: TenantScope, id: bigint, code: ErrorCode): Promise<void> {
    const roleIds = await this.permissions.getUserRoleIds(ts, id, manager);
    if (roleIds.length === 0) {
      return;
    }
    const roles = await this.roles.getRolesByIds(ts, roleIds, manager);
    if (roles.some((role) => role.code === ROLE_CODE_SUPER_ADMIN || role.code === ROLE_CODE_TENANT_ADMIN)) {
      throw exception(code);
    }
  }

  /**
   * userMapper.insert(BeanUtils.toBean(importUser, AdminUserDO.class).setPassword(encodePassword(initPassword)).setPostIds(空集合))：
   * 为 null 的字段不写，取列默认值；昵称为 null 时违反 NOT NULL，写库失败（系统异常，整个事务回滚）。
   */
  private async insertUser(
    manager: EntityManager,
    operator: bigint | null,
    ts: TenantScope,
    row: UserImportExcelVO,
    username: string,
    initPassword: string,
  ): Promise<void> {
    if (row.nickname === null) {
      throw new SystemError('system_users.nickname 不能为 null');
    }
    const values: Record<string, unknown> = {
      username,
      password: await encodePassword(initPassword),
      nickname: row.nickname,
      post_ids: '[]',
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'dept_id', row.deptId);
    setIfNotNull(values, 'email', row.email);
    setIfNotNull(values, 'mobile', row.mobile);
    setIfNotNull(values, 'sex', row.sex);
    setIfNotNull(values, 'status', row.status);
    await this.repository.insert(manager, ts, values);
  }
}
