/**
 * 部门数据权限，对应 Java yudao-spring-boot-starter-biz-data-permission 的 framework.datapermission
 * （DeptDataPermissionRule、`@DataPermission(enable = false)`）与 yudao-common 的 DeptDataPermissionRespDTO。
 *
 * 只作用于 system_users（dept_id、id）与 system_dept（id），由这两个 repository 显式拼条件，不做通用的 SQL 改写
 * （nodejs/AGENTS.md 第 6 节）。条件形态同 Java：
 *   - all 为真：不加条件；
 *   - 部门条件 `dept_col IN (...)` 与本人条件 `user_col = 登录用户` 取并集；
 *   - 两者都没有时恒假（Java 生成 `null = null`）。
 * Java 的规则对查询、计数、更新、删除都生效，repository 同样处理。
 */
import type { ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import { SystemError } from '../common/exception/service-exception.js';
import { param } from '../db/where.js';

/** DeptDataPermissionRespDTO：deptIds 可含角色历史数据里的 null 成员（Java Set<Long>）。 */
export interface DeptDataPermission {
  readonly all: boolean;
  readonly self: boolean;
  readonly deptIds: ReadonlyArray<bigint | null>;
}

type Query = SelectQueryBuilder<ObjectLiteral> | UpdateQueryBuilder<ObjectLiteral>;

export class DataPermissionScope {
  private constructor(
    private readonly userId: bigint | null,
    private readonly permission: DeptDataPermission,
    readonly ignoreReason: string | null,
  ) {}

  /** 按登录管理员的部门数据权限过滤。 */
  static of(userId: bigint, permission: DeptDataPermission): DataPermissionScope {
    return new DataPermissionScope(userId, permission, null);
  }

  /**
   * 不过滤，写明依据：Java `@DataPermission(enable = false)`、`DataPermissionUtils.executeIgnore`，或 Java 规则本身
   * 不生效的情形（未登录、非管理员、跨租户访问的 skipPermissionCheck）。
   */
  static ignore(reason: string): DataPermissionScope {
    if (reason.trim() === '') {
      throw new Error('关闭数据权限必须写明原因');
    }
    return new DataPermissionScope(null, { all: true, self: false, deptIds: [] }, reason);
  }

  get ignored(): boolean {
    return this.ignoreReason !== null;
  }

  /** system_users 的条件：`dept_id IN (...) OR id = 登录用户`。alias 为表别名，UPDATE 时不传。 */
  users<Q extends Query>(query: Q, alias?: string): Q {
    return this.apply(query, column(alias, 'dept_id'), column(alias, 'id'));
  }

  /** system_dept 的条件：`id IN (...)`；没有本人列，只有「仅本人」权限时看不到任何部门。 */
  dept<Q extends Query>(query: Q, alias?: string): Q {
    return this.apply(query, column(alias, 'id'), null);
  }

  private apply<Q extends Query>(query: Q, deptColumn: string, userColumn: string | null): Q {
    if (this.ignored || this.permission.all) {
      return query;
    }
    if (this.permission.deptIds.includes(null)) {
      // DeptDataPermissionRule#buildDeptExpression：convertList(deptIds, LongValue::new) 把 null 拆箱成 long 时 NPE
      throw new SystemError('部门数据权限的部门编号含 null，DeptDataPermissionRule 拼条件时拆箱失败');
    }
    const hasDept = this.permission.deptIds.length > 0;
    const hasUser = this.permission.self && userColumn !== null && this.userId !== null;
    const depts = param('dept');
    const user = param('user');
    const parameters = { [depts]: this.permission.deptIds.map(String), [user]: String(this.userId) };
    if (hasDept && hasUser) {
      query.andWhere(`(${deptColumn} IN (:...${depts}) OR ${userColumn} = :${user})`, parameters);
    } else if (hasDept) {
      query.andWhere(`${deptColumn} IN (:...${depts})`, parameters);
    } else if (hasUser) {
      query.andWhere(`${userColumn} = :${user}`, parameters);
    } else {
      query.andWhere('1 = 0');
    }
    return query;
  }

  /** DeptServiceImpl#validateDeptListDataScope 对 null 部门编号的判定：只有不过滤或全部数据权限时通过。 */
  allowsNullDept(): boolean {
    return this.ignored || this.permission.all;
  }

  /** DeptServiceImpl#validateDeptListDataScope：部门是否在可操作范围内。 */
  allowsDept(deptId: bigint): boolean {
    return this.ignored || this.permission.all || this.permission.deptIds.includes(deptId);
  }

  toString(): string {
    return this.ignored ? `ignore(${this.ignoreReason})` : `dataScope(user=${this.userId})`;
  }
}

function column(alias: string | undefined, name: string): string {
  return alias ? `${alias}.${name}` : name;
}
