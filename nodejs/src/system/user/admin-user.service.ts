/**
 * 用户管理（AdminUserServiceImpl 的管理部分与个人中心）。system_users 带租户并受部门数据权限约束；唯一性与部门、岗位
 * 校验按 Java 用 DataPermissionUtils.executeIgnore 忽略数据权限。
 *
 * 一致性（与 Go 相同的增强）：禁用、删除用户在 READ COMMITTED 事务里先锁用户行，再在同一事务里吊销令牌，提交后清缓存；
 * 签发令牌时对用户行加共享锁并复核状态，因此禁用或删除提交后不会再签出该用户的令牌。
 */
import { hash } from '@node-rs/bcrypt';
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { readCommittedTransaction, transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { type ErrorCode, exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import {
  dispatchOperateLogs,
  OperateLogDiff,
  type OperateLogRecord,
  type OperateLogRequest,
} from '../../framework/operatelog/operate-log.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { ConfigApi } from '../../infra/api/config.api.js';
import type { Dept } from '../dept/dept.repository.js';
import { DeptService } from '../dept/dept.service.js';
import { DictService } from '../dict/dict.service.js';
import type { AdminUser } from '../entity/tables.js';
import { DictTypes, LogRecordType, ROLE_CODE_SUPER_ADMIN, ROLE_CODE_TENANT_ADMIN } from '../enums/index.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { OperateLogService } from '../logger/operate-log.service.js';
import { OAuth2TokenService } from '../oauth2/oauth2-token.service.js';
import { PermissionService } from '../grant/permission.service.js';
import { RoleService } from '../role/role.service.js';
import { postSimple } from '../post/post.dto.js';
import { PostService } from '../post/post.service.js';
import { TenantRepository } from '../tenant/tenant.repository.js';
import { AdminUserRepository, type AdminUserRow, type UserPageQuery } from './admin-user.repository.js';
import { profileResp, type UserProfileRespVO, type UserProfileUpdatePasswordReqVO, type UserProfileUpdateReqVO, type UserSaveReqVO } from './user.dto.js';
import { passwordBytes, UserService } from './user.service.js';

/** AdminUserServiceImpl#validateUserForCreateOrUpdate 用 DataPermissionUtils.executeIgnore 包裹。 */
const VALIDATE_IGNORE = DataPermissionScope.ignore('AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore');

/** UserProfileController#getUserProfile 标注 @DataPermission(enable = false)。 */
const PROFILE_IGNORE = DataPermissionScope.ignore('UserProfileController#getUserProfile @DataPermission(enable = false)');

/** BCryptPasswordEncoder#encode（强度 10），按 Java 的 UTF-8 字节哈希。 */
export function encodePassword(raw: string): Promise<string> {
  return hash(passwordBytes(raw), { cost: 10, version: '2a' });
}

function text(value: number | bigint | null): string | null {
  return value === null ? null : String(value);
}

/** 用户操作日志；模板里的变量全部为空串时 mzt 不记录（LogRecordInterceptor#saveLog）。 */
function userRecord(subType: string, bizId: bigint, nickname: string, action: string, ...extra: string[]): OperateLogRecord | null {
  if (nickname === '' && extra.join('') === '') {
    return null;
  }
  return { type: LogRecordType.USER, subType, bizId, action };
}

/** validateUserForCreateOrUpdate 校验的字段。 */
type UniqueFields = Pick<UserSaveReqVO, 'username' | 'mobile' | 'email' | 'deptId' | 'postIds'>;

/** AdminUserServiceImpl.USER_REGISTER_ENABLED_KEY。 */
const USER_REGISTER_ENABLED_KEY = 'system.user.register-enabled';

/** 请求里的岗位：去掉 null 成员（null 成员由 validateUserForCreateOrUpdate 先报错）。 */
function postIdsOf(req: UniqueFields): bigint[] | null {
  return req.postIds === null ? null : req.postIds.filter((id): id is bigint => id !== null);
}

@Injectable()
export class AdminUserService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(AdminUserRepository) private readonly repository: AdminUserRepository,
    @Inject(TenantRepository) private readonly tenants: TenantRepository,
    @Inject(DeptService) private readonly depts: DeptService,
    @Inject(PostService) private readonly posts: PostService,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(RoleService) private readonly roles: RoleService,
    @Inject(DictService) private readonly dicts: DictService,
    @Inject(OperateLogService) private readonly logs: OperateLogService,
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(UserService) private readonly users: UserService,
    @Inject(ConfigApi) private readonly configs: ConfigApi,
  ) {}

  private now(): string {
    return this.clock.format(new Date());
  }

  private async dispatch(ts: TenantScope, op: OperateLogRequest, record: OperateLogRecord | null): Promise<void> {
    if (record !== null) {
      await dispatchOperateLogs(this.logs, ts.id, op, record);
    }
  }

  private selectById(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<AdminUserRow | null> {
    return this.repository.selectOne(manager, ts, ds, this.clock, 'id', id);
  }

  // ---------- 创建 ----------

  /** 管理后台创建用户：独立事务，提交后写「创建用户」操作日志。 */
  async createUserWithLog(op: OperateLogRequest, ts: TenantScope, ds: DataPermissionScope, req: UserSaveReqVO): Promise<bigint> {
    const [id, record] = await transaction(this.dataSource, (manager) => this.createUser(manager, ts, ds, op.userId, req));
    await this.dispatch(ts, op, record);
    return id;
  }

  /**
   * AdminUserServiceImpl#createUser：在调用方事务里校验租户账号额度（计数受数据权限约束）与唯一性，插入用户和用户岗位，
   * 返回编号与「创建用户」操作日志（昵称为空时 mzt 不记录，为 null）。
   */
  async createUser(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    operator: bigint | null,
    req: UserSaveReqVO,
  ): Promise<[bigint, OperateLogRecord | null]> {
    await this.validateAccountCount(manager, ts, ds);
    await this.validateUserForCreateOrUpdate(manager, ts, null, req);
    if (req.password === null) {
      // 创建时 id 不为空跳过了密码校验：Java BCrypt 编码 null 抛异常
      throw new SystemError('密码为 null');
    }
    if (req.nickname === null) {
      throw new SystemError('system_users.nickname 不能为 null');
    }
    const requested = postIdsOf(req);
    const postIds = requested === null ? null : hashSetOrder(requested);
    const values: Record<string, unknown> = {
      username: req.username,
      password: await encodePassword(req.password),
      nickname: req.nickname,
      status: CommonStatus.ENABLE,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    setIfNotNull(values, 'dept_id', req.deptId);
    if (postIds !== null) {
      values.post_ids = `[${postIds.join(',')}]`;
    }
    setIfNotNull(values, 'email', req.email);
    setIfNotNull(values, 'mobile', req.mobile);
    setIfNotNull(values, 'sex', req.sex);
    setIfNotNull(values, 'avatar', req.avatar);
    putRequestedId(values, req.id);
    const id = insertedId(req.id, await this.repository.insert(manager, ts, values));
    if (postIds !== null && postIds.length > 0) {
      await this.posts.insertUserPosts(manager, ts, operator, id, postIds);
    }
    return [id, userRecord('创建用户', id, req.nickname, `创建了用户【${req.nickname}】`)];
  }

  /**
   * AdminUserServiceImpl#registerUser（不在事务里）：参数 system.user.register-enabled 恰为 "true" 才开放（删除参数同关闭）
   * → 租户账号额度 → 账号唯一 → 插入启用的用户（审计字段的操作人为请求带有效令牌时的用户）。返回签发令牌用的用户。
   */
  async registerUser(
    ts: TenantScope,
    ds: DataPermissionScope,
    operator: bigint | null,
    username: string,
    nickname: string,
    password: string,
  ): Promise<AdminUser> {
    if ((await this.configs.getConfigValueByKey(USER_REGISTER_ENABLED_KEY)) !== 'true') {
      throw exception(ErrorCodes.USER_REGISTER_DISABLED);
    }
    const manager = this.dataSource.manager;
    // 忽略租户的上下文在这里按系统异常（同创建用户）
    await this.validateAccountCount(manager, ts, ds);
    const tenantId = ts.id as bigint;
    await this.validateUserForCreateOrUpdate(manager, ts, null, { username, mobile: null, email: null, deptId: null, postIds: null });
    const encoded = await encodePassword(password);
    const values = { username, password: encoded, nickname, status: CommonStatus.ENABLE, ...insertAudit(this.now(), operator) };
    const id = insertedId(null, await this.repository.insert(manager, ts, values));
    return {
      id,
      username,
      password: encoded,
      nickname,
      deptId: null,
      email: null,
      avatar: null,
      status: CommonStatus.ENABLE,
      tenantId,
    };
  }

  /** TenantServiceImpl#handleTenantInfo + userMapper.selectCount()：租户内（受数据权限约束的）用户数达到账号额度时拒绝。 */
  private async validateAccountCount(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope): Promise<void> {
    if (ts.id === null) {
      throw new SystemError('创建用户需要租户上下文');
    }
    const accountCount = await this.tenants.selectAccountCount(manager, ts.id);
    if (accountCount === null) {
      throw new SystemError('当前租户不存在');
    }
    if ((await this.repository.count(manager, ts, ds)) >= BigInt(accountCount)) {
      throw exception(ErrorCodes.USER_COUNT_MAX, accountCount);
    }
  }

  /** AdminUserServiceImpl#validateUserForCreateOrUpdate（忽略数据权限）。 */
  private async validateUserForCreateOrUpdate(
    manager: EntityManager,
    ts: TenantScope,
    id: bigint | null,
    req: UniqueFields,
  ): Promise<AdminUserRow | null> {
    let old: AdminUserRow | null = null;
    if (id !== null) {
      old = await this.selectById(manager, ts, VALIDATE_IGNORE, id);
      if (old === null) {
        throw exception(ErrorCodes.USER_NOT_EXISTS);
      }
    }
    await this.validateUnique(manager, ts, VALIDATE_IGNORE, id, 'username', req.username, ErrorCodes.USER_USERNAME_EXISTS);
    await this.validateUnique(manager, ts, VALIDATE_IGNORE, id, 'mobile', req.mobile, ErrorCodes.USER_MOBILE_EXISTS);
    await this.validateUnique(manager, ts, VALIDATE_IGNORE, id, 'email', req.email, ErrorCodes.USER_EMAIL_EXISTS);
    if (req.deptId !== null) {
      await this.depts.validateDeptList(ts, VALIDATE_IGNORE, [req.deptId], manager);
    }
    if (req.postIds !== null && req.postIds.some((postId) => postId === null)) {
      // Java validatePostList 先遍历到 null（HashSet 里排第一），selectById(null) 为空
      throw exception(ErrorCodes.POST_NOT_FOUND);
    }
    await this.posts.validatePostList(ts, postIdsOf(req) ?? [], manager);
    return old;
  }

  /** validateUsernameUnique、validateMobileUnique、validateEmailUnique：空白值跳过（StrUtil.isBlank）。 */
  private async validateUnique(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    id: bigint | null,
    column: 'username' | 'mobile' | 'email',
    value: string | null,
    code: ErrorCode,
  ): Promise<void> {
    if (value === null || isBlank(value)) {
      return;
    }
    const found = await this.repository.selectOne(manager, ts, ds, this.clock, column, value);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(code);
    }
  }

  // ---------- 修改 ----------

  /**
   * AdminUserServiceImpl#updateUser：不改密码；只写非 null 的字段（更新受数据权限约束，范围外的用户不更新但照常返回成功）；
   * 用户岗位按请求重建（postIds 为 null 时清空关联表，但不改 post_ids 列）；提交后写带字段差异的操作日志。
   */
  async updateUser(op: OperateLogRequest, ts: TenantScope, ds: DataPermissionScope, req: UserSaveReqVO): Promise<void> {
    req.password = null;
    const record = await transaction(this.dataSource, async (manager): Promise<OperateLogRecord | null> => {
      const old = await this.validateUserForCreateOrUpdate(manager, ts, req.id, req);
      const postIds = postIdsOf(req);
      if (req.id === null || old === null) {
        // MyBatis-Plus updateById 的 id 为 null 时不更新；插入用户岗位时省略为 null 的 user_id，落到列的默认值 0（按
        // user_id 为 null 查不到已有的行，每次都插入）；昵称、头像不为 null 时取修改前的用户比较
        // （publishUserProfileUpdatedIfChanged）出错，连同岗位一起回滚；mzt 不记录日志
        if (postIds !== null && postIds.length > 0) {
          await this.posts.insertUserPosts(manager, ts, op.userId, 0n, hashSetOrder(postIds));
        }
        if (req.nickname !== null || req.avatar !== null) {
          throw new SystemError('修改用户没有编号，取不到修改前的用户');
        }
        return null;
      }
      const values: Record<string, unknown> = { ...updateAudit(this.now(), op.userId) };
      setIfNotNull(values, 'username', req.username);
      setIfNotNull(values, 'nickname', req.nickname);
      setIfNotNull(values, 'remark', req.remark);
      setIfNotNull(values, 'dept_id', req.deptId);
      if (postIds !== null) {
        values.post_ids = `[${hashSetOrder(postIds).join(',')}]`;
      }
      setIfNotNull(values, 'email', req.email);
      setIfNotNull(values, 'mobile', req.mobile);
      setIfNotNull(values, 'sex', req.sex);
      setIfNotNull(values, 'avatar', req.avatar);
      await this.repository.updateById(manager, ts, ds, req.id, values);
      await this.updateUserPost(manager, ts, op.userId, req.id, postIds ?? []);
      const diff = await this.userDiff(manager, ts, ds, old, req, postIds);
      return userRecord('更新用户', req.id, old.nickname, `更新了用户【${old.nickname}】: ${diff}`, diff);
    });
    await this.dispatch(ts, op, record);
  }

  /** AdminUserServiceImpl#updateUserPost。 */
  private async updateUserPost(manager: EntityManager, ts: TenantScope, operator: bigint | null, userId: bigint, postIds: readonly bigint[]): Promise<void> {
    const wanted = hashSetOrder(postIds);
    const current = hashSetOrder(await this.posts.getUserPostIds(ts, userId, manager));
    const created = wanted.filter((id) => !current.includes(id));
    const removed = current.filter((id) => !wanted.includes(id));
    if (created.length > 0) {
      await this.posts.insertUserPosts(manager, ts, operator, userId, created);
    }
    if (removed.length > 0) {
      await this.posts.deleteUserPosts(manager, ts, userId, removed);
    }
  }

  /**
   * UserSaveReqVO 上 @DiffLogField 字段的差异：部门显示部门名（受数据权限约束，查不到为空串），岗位显示岗位名，性别显示
   * 字典标签。
   */
  private async userDiff(
    manager: EntityManager,
    ts: TenantScope,
    ds: DataPermissionScope,
    old: AdminUserRow,
    req: UserSaveReqVO,
    postIds: readonly bigint[] | null,
  ): Promise<string> {
    const deptName = async (id: bigint | null): Promise<string> =>
      id === null ? '' : ((await this.depts.getDeptMap(ts, ds, [id], manager)).get(id)?.name ?? '');
    const postName = async (id: bigint): Promise<string> => (await this.posts.getPost(ts, id, manager))?.name ?? '';
    const sexLabel = async (value: string | null): Promise<string> =>
      value === null || value === '' ? '' : ((await this.dicts.parseDictDataLabel(DictTypes.USER_SEX, value, manager)) ?? '');
    const oldSex = text(old.sex);
    const newSex = text(req.sex);
    const oldPosts = hashSetOrder(old.postIds ?? []);
    const newPosts = hashSetOrder(postIds ?? []);
    const added: string[] = [];
    for (const id of newPosts.filter((item) => !oldPosts.includes(item))) {
      added.push(await postName(id));
    }
    const removed: string[] = [];
    for (const id of oldPosts.filter((item) => !newPosts.includes(item))) {
      removed.push(await postName(id));
    }
    return new OperateLogDiff()
      .scalar('username', '用户账号', old.username, req.username)
      .scalar('nickname', '用户昵称', old.nickname, req.nickname)
      .scalar('remark', '备注', old.remark, req.remark)
      .scalarShown('deptId', '部门', text(old.deptId), text(req.deptId), await deptName(old.deptId), await deptName(req.deptId))
      .set('postIds', '岗位', added, removed)
      .scalar('email', '用户邮箱', old.email, req.email)
      .scalar('mobile', '手机号码', old.mobile, req.mobile)
      .scalarShown('sex', '用户性别', oldSex, newSex, await sexLabel(oldSex), await sexLabel(newSex))
      .scalar('avatar', '用户头像', old.avatar, req.avatar)
      .toString();
  }

  /** AdminUserServiceImpl#updateUserPassword(id, password)：提交后写「重置用户密码」操作日志。 */
  async updateUserPassword(op: OperateLogRequest, ts: TenantScope, ds: DataPermissionScope, id: bigint, password: string): Promise<void> {
    const record = await this.updateUserPasswordTx(this.dataSource.manager, op, ts, ds, id, password);
    await this.dispatch(ts, op, record);
  }

  /** 在调用方事务里执行 updateUserPassword 的校验与更新，返回提交后要写的操作日志（{@link dispatchLog}）。 */
  async updateUserPasswordTx(
    manager: EntityManager,
    op: OperateLogRequest,
    ts: TenantScope,
    ds: DataPermissionScope,
    id: bigint,
    password: string,
  ): Promise<OperateLogRecord | null> {
    const found = await this.validateUserExists(manager, ts, ds, id);
    const values = { password: await encodePassword(password), ...updateAudit(this.now(), op.userId) };
    await this.repository.updateById(manager, ts, ds, id, values);
    return userRecord('重置用户密码', id, found.nickname, `重置了用户【${found.nickname}】的密码`);
  }

  /** 事务提交后写操作日志（匿名请求不写）。 */
  dispatchLog(ts: TenantScope, op: OperateLogRequest, record: OperateLogRecord | null): Promise<void> {
    return this.dispatch(ts, op, record);
  }

  private async validateUserExists(manager: EntityManager, ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<AdminUserRow> {
    const found = await this.selectById(manager, ts, ds, id);
    if (found === null) {
      throw exception(ErrorCodes.USER_NOT_EXISTS);
    }
    return found;
  }

  /** AdminUserServiceImpl#validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。 */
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
   * AdminUserServiceImpl#updateUserStatus（READ COMMITTED）：禁用时校验不是管理员；用户行匹配且为禁用时在同一事务里吊销该
   * 用户的令牌（状态本来就是禁用的幂等请求也吊销），提交后清缓存。
   */
  async updateUserStatus(operator: bigint | null, ts: TenantScope, ds: DataPermissionScope, id: bigint, status: number): Promise<void> {
    const revoked = await readCommittedTransaction(this.dataSource, async (manager) => {
      await this.validateUserExists(manager, ts, ds, id);
      const disable = status === CommonStatus.DISABLE;
      if (disable) {
        await this.validateUserNotAdmin(manager, ts, id, ErrorCodes.USER_ADMIN_NOT_ALLOW_DISABLE);
      }
      const matched = await this.repository.lockById(manager, ts, ds, id);
      await this.repository.updateById(manager, ts, ds, id, { status, ...updateAudit(this.now(), operator) });
      return matched && disable ? this.tokens.removeAdminUserTokens(manager, ts, [id], operator) : [];
    });
    await this.tokens.uncacheAfterCommit(revoked);
  }

  // ---------- 删除 ----------

  /**
   * AdminUserServiceImpl#deleteUser（READ COMMITTED）：删除成功时同一事务里吊销令牌；删除用户角色与用户岗位；提交后清缓存
   * 并写「删除用户」操作日志。
   */
  async deleteUser(op: OperateLogRequest, ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<void> {
    const [revoked, record] = await readCommittedTransaction(
      this.dataSource,
      async (manager): Promise<[string[], OperateLogRecord | null]> => {
        const found = await this.validateUserExists(manager, ts, ds, id);
        await this.validateUserNotAdmin(manager, ts, id, ErrorCodes.USER_ADMIN_NOT_ALLOW_DELETE);
        const deleted = await this.repository.deleteById(manager, ts, ds, id, updateAudit(this.now(), op.userId));
        const tokens = deleted > 0 ? await this.tokens.removeAdminUserTokens(manager, ts, [id], op.userId) : [];
        await this.permissions.processUserDeleted(manager, ts, id);
        await this.posts.deleteUserPosts(manager, ts, id, null);
        return [tokens, userRecord('删除用户', id, found.nickname, `删除了用户【${found.nickname}】`)];
      },
    );
    await this.tokens.uncacheAfterCommit(revoked);
    await this.dispatch(ts, op, record);
  }

  /**
   * AdminUserServiceImpl#deleteUserList（READ COMMITTED）：先逐个校验不是管理员；按编号升序去重删除；只吊销实际删除的用户的
   * 令牌；没有操作日志。ids 含 null 成员时，Java 校验（null 没有角色，通过）、删除之后，在 processUserDeleted(null) 的
   * @CacheEvict 上因缓存键为 null 失败，整体回滚，按系统异常返回。
   */
  async deleteUserList(operator: bigint | null, ts: TenantScope, ds: DataPermissionScope, list: LongList): Promise<void> {
    const audit = updateAudit(this.now(), operator);
    const revoked = await readCommittedTransaction(this.dataSource, async (manager) => {
      for (const id of list.values) {
        await this.validateUserNotAdmin(manager, ts, id, ErrorCodes.USER_ADMIN_NOT_ALLOW_DELETE);
      }
      if (list.hasNull) {
        throw new SystemError('批量删除用户的编号含 null（缓存键为 null）');
      }
      const sorted = [...new Set(list.values)].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      const deletedIds: bigint[] = [];
      for (const id of sorted) {
        if ((await this.repository.deleteById(manager, ts, ds, id, audit)) > 0) {
          deletedIds.push(id);
        }
      }
      const tokens = await this.tokens.removeAdminUserTokens(manager, ts, deletedIds, operator);
      for (const id of list.values) {
        await this.permissions.processUserDeleted(manager, ts, id);
        await this.posts.deleteUserPosts(manager, ts, id, null);
      }
      return tokens;
    });
    await this.tokens.uncacheAfterCommit(revoked);
  }

  // ---------- 查询 ----------

  /**
   * AdminUserServiceImpl#getUserPage：按角色筛选时先取角色的用户（没有时直接返回空页）；按部门筛选时包含子部门（子部门查询
   * 受数据权限约束）。
   */
  async getUserPage(
    ts: TenantScope,
    ds: DataPermissionScope,
    req: Omit<UserPageQuery, 'deptIds' | 'userIds'> & { deptId: bigint | null; roleId: bigint | null },
  ): Promise<PageResult<AdminUserRow>> {
    let userIds: bigint[] | null = null;
    if (req.roleId !== null) {
      userIds = await this.permissions.getUserIdsByRoleId(ts, req.roleId);
      if (userIds.length === 0) {
        return { list: [], total: 0n };
      }
    }
    let deptIds: bigint[] | null = null;
    if (req.deptId !== null) {
      deptIds = [...(await this.depts.getChildDeptList(ts, ds, [req.deptId])).map((dept) => dept.id), req.deptId];
    }
    return this.repository.selectPage(this.dataSource.manager, ts, ds, this.clock, { ...req, deptIds, userIds });
  }

  /** AdminUserServiceImpl#getUserList(ids)。 */
  getUserList(ts: TenantScope, ds: DataPermissionScope, ids: readonly bigint[]): Promise<AdminUserRow[]> {
    return this.repository.selectByIds(this.dataSource.manager, ts, ds, this.clock, ids);
  }

  /** AdminUserMapper#selectListByStatusAndDeptId。 */
  getUserListByStatus(ts: TenantScope, ds: DataPermissionScope, status: number, deptId: bigint | null): Promise<AdminUserRow[]> {
    return this.repository.selectListByStatus(this.dataSource.manager, ts, ds, this.clock, status, deptId);
  }

  /** AdminUserMapper#selectListByNickname。 */
  getUserListByNickname(ts: TenantScope, ds: DataPermissionScope, nickname: string): Promise<AdminUserRow[]> {
    return this.repository.selectListByNickname(this.dataSource.manager, ts, ds, this.clock, nickname);
  }

  /** AdminUserServiceImpl#getUser（受数据权限约束）。 */
  getUser(ts: TenantScope, ds: DataPermissionScope, id: bigint): Promise<AdminUserRow | null> {
    return this.selectById(this.dataSource.manager, ts, ds, id);
  }

  /** 用户的部门（DeptService#getDeptMap，受数据权限约束）。 */
  deptMap(ts: TenantScope, ds: DataPermissionScope, users: readonly AdminUserRow[]): Promise<Map<bigint, Dept>> {
    const ids = users.flatMap((user) => (user.deptId === null ? [] : [user.deptId]));
    return this.depts.getDeptMap(ts, ds, ids);
  }

  // ---------- 个人中心 ----------

  /** UserProfileController#getUserProfile（@DataPermission(enable = false)）。 */
  async getUserProfile(ts: TenantScope, userId: bigint): Promise<UserProfileRespVO> {
    const manager = this.dataSource.manager;
    const found = await this.selectById(manager, ts, PROFILE_IGNORE, userId);
    if (found === null) {
      throw new SystemError('登录用户不存在');
    }
    const roles = await this.roles.getRolesByIds(ts, await this.permissions.getUserRoleIds(ts, userId));
    let dept: Dept | null = null;
    if (found.deptId !== null) {
      dept = (await this.depts.getDeptMap(ts, PROFILE_IGNORE, [found.deptId])).get(found.deptId) ?? null;
    }
    const posts = found.postIds !== null && found.postIds.length > 0 ? (await this.posts.getPostList(ts, found.postIds)).map(postSimple) : null;
    return profileResp(
      found,
      roles.map((role) => ({ id: role.id, name: role.name })),
      dept,
      posts,
    );
  }

  /** AdminUserServiceImpl#updateUserProfile（受数据权限约束）。 */
  async updateUserProfile(ts: TenantScope, ds: DataPermissionScope, userId: bigint, req: UserProfileUpdateReqVO): Promise<void> {
    const manager = this.dataSource.manager;
    await this.validateUserExists(manager, ts, ds, userId);
    await this.validateUnique(manager, ts, ds, userId, 'email', req.email, ErrorCodes.USER_EMAIL_EXISTS);
    await this.validateUnique(manager, ts, ds, userId, 'mobile', req.mobile, ErrorCodes.USER_MOBILE_EXISTS);
    const values: Record<string, unknown> = { ...updateAudit(this.now(), userId) };
    setIfNotNull(values, 'nickname', req.nickname);
    setIfNotNull(values, 'email', req.email);
    setIfNotNull(values, 'mobile', req.mobile);
    setIfNotNull(values, 'sex', req.sex);
    setIfNotNull(values, 'avatar', req.avatar);
    await this.repository.updateById(manager, ts, ds, userId, values);
  }

  /** AdminUserServiceImpl#updateUserPassword(id, reqVO)：校验旧密码后更新（受数据权限约束）。 */
  async updateUserProfilePassword(ts: TenantScope, ds: DataPermissionScope, userId: bigint, req: UserProfileUpdatePasswordReqVO): Promise<void> {
    const manager = this.dataSource.manager;
    const found = await this.validateUserExists(manager, ts, ds, userId);
    if (!(await this.users.isPasswordMatch(req.oldPassword as string, found.password))) {
      throw exception(ErrorCodes.USER_PASSWORD_FAILED);
    }
    const values = { password: await encodePassword(req.newPassword as string), ...updateAudit(this.now(), userId) };
    await this.repository.updateById(manager, ts, ds, userId, values);
  }
}
