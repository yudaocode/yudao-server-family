/**
 * 租户作用域（根规范第 5 节、nodejs/AGENTS.md 第 6 节）：访问带 tenant_id 的表时，repository 方法必须接收它，
 * 并经 `applyTenant` 取已加好条件的查询。不从 AsyncLocalStorage 隐式读取。
 *
 * 忽略租户必须显式构造并写明原因，对应 Java @TenantIgnore 或 TenantUtils.executeIgnore。
 */
import type { ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

export class TenantScope {
  private constructor(
    private readonly tenantId: bigint | null,
    readonly ignoreReason: string | null,
  ) {}

  /** 限定在某个租户内。 */
  static of(tenantId: bigint): TenantScope {
    return new TenantScope(tenantId, null);
  }

  /** 忽略租户，必须写明原因（对应 Java @TenantIgnore 的依据）。 */
  static ignore(reason: string): TenantScope {
    if (reason.trim() === '') {
      throw new Error('忽略租户必须写明原因');
    }
    return new TenantScope(null, reason);
  }

  get ignored(): boolean {
    return this.tenantId === null;
  }

  /** 限定的租户编号；忽略租户时为 null。 */
  get id(): bigint | null {
    return this.tenantId;
  }

  /** 插入行时写入的 tenant_id：忽略租户的作用域不能用于插入带租户的表。 */
  insertId(): bigint {
    if (this.tenantId === null) {
      throw new Error(`忽略租户的作用域不能写入带租户的表（${this.ignoreReason}）`);
    }
    return this.tenantId;
  }

  toString(): string {
    return this.tenantId === null ? `ignore(${this.ignoreReason})` : `tenant(${this.tenantId})`;
  }
}

let parameterSequence = 0;

/** 给查询加上 `{alias}.tenant_id = :tenantId`；忽略租户时原样返回。联表时对每张带租户的表各调用一次。 */
export function applyTenant<Q extends SelectQueryBuilder<ObjectLiteral> | UpdateQueryBuilder<ObjectLiteral>>(
  query: Q,
  scope: TenantScope,
  alias?: string,
): Q {
  if (scope.id === null) {
    return query;
  }
  parameterSequence = (parameterSequence + 1) % 1_000_000;
  const name = `tenantScope${parameterSequence}`;
  const column = alias ? `${alias}.tenant_id` : 'tenant_id';
  query.andWhere(`${column} = :${name}`, { [name]: scope.id.toString() });
  return query;
}
