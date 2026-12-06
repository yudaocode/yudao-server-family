/**
 * 与业务表无关的列与方言辅助：bigint、bit(1)、逻辑删除、审计字段。业务 SQL 留在各功能的 repository 里。
 */
import type { EntityManager, ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

/** mysql2 以字符串读出的 bigint（也接受 number、bigint）转成 bigint。 */
export function toBigInt(value: unknown): bigint {
  if (typeof value === 'bigint') {
    return value;
  }
  if (typeof value === 'number' && Number.isSafeInteger(value)) {
    return BigInt(value);
  }
  if (typeof value === 'string' && /^-?\d+$/.test(value)) {
    return BigInt(value);
  }
  throw new TypeError(`无法转成 bigint 的列值：${String(value)}`);
}

/** 可空的 bigint 列。 */
export function toBigIntOrNull(value: unknown): bigint | null {
  return value === null || value === undefined ? null : toBigInt(value);
}

/** int、tinyint 列（mysql2 读成 number）。 */
export function toInt(value: unknown): number {
  if (typeof value === 'number') {
    return value;
  }
  if (typeof value === 'string' && /^-?\d+$/.test(value)) {
    return Number(value);
  }
  throw new TypeError(`无法转成整数的列值：${String(value)}`);
}

/** MySQL bit(1) 读成 Buffer；PostgreSQL boolean 读成 boolean。 */
export function bitToBoolean(value: unknown): boolean {
  if (Buffer.isBuffer(value)) {
    return value.length > 0 && value[value.length - 1] === 1;
  }
  if (typeof value === 'boolean') {
    return value;
  }
  if (typeof value === 'number') {
    return value !== 0;
  }
  throw new TypeError(`无法转成布尔的 bit 列值：${String(value)}`);
}

/** 可空的字符串列。 */
export function toStringOrNull(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  return String(value);
}

/** 查询只看未删除的行（`{alias}.deleted = 0`），对应 MyBatis-Plus 逻辑删除。 */
export function notDeleted<Q extends SelectQueryBuilder<ObjectLiteral> | UpdateQueryBuilder<ObjectLiteral>>(
  query: Q,
  alias?: string,
): Q {
  query.andWhere(alias ? `${alias}.deleted = 0` : 'deleted = 0');
  return query;
}

/**
 * 审计字段（DefaultDBFieldHandler）：creator、updater 取本次请求的登录用户；匿名请求不写这两列（MyBatis-Plus
 * 不插入为 null 的字段，取列默认值）。
 */
export function auditColumns(operator: bigint | null): Record<string, string> {
  if (operator === null) {
    return {};
  }
  return { creator: operator.toString(), updater: operator.toString() };
}

/** 查询参数：bigint 转成十进制文本交给驱动（mysql2 的转义不处理 bigint）。Date 由调用方先经 ZoneClock 格式化。 */
export function sqlValue(value: unknown): unknown {
  if (typeof value === 'bigint') {
    return value.toString();
  }
  if (value instanceof Date) {
    throw new TypeError('Date 需要先经 ZoneClock 格式化成本地时间文本');
  }
  if (Array.isArray(value)) {
    return value.map((item: unknown) => sqlValue(item));
  }
  return value;
}

/** 插入一行，列出要写的列，返回自增主键。 */
export async function insertRow(
  manager: EntityManager,
  table: string,
  values: Record<string, unknown>,
): Promise<bigint> {
  const converted: Record<string, unknown> = {};
  for (const [column, value] of Object.entries(values)) {
    converted[column] = sqlValue(value);
  }
  const result = await manager
    .createQueryBuilder()
    .insert()
    .into(table, Object.keys(converted))
    .values(converted)
    .execute();
  const raw = result.raw as { insertId?: unknown } | undefined;
  return toBigInt(raw?.insertId);
}

/** UPDATE/DELETE 影响的行数（mysql2 的 affectedRows）。 */
export function affectedRows(result: { affected?: number | null; raw?: unknown }): number {
  if (typeof result.affected === 'number') {
    return result.affected;
  }
  const raw = result.raw as { affectedRows?: number } | undefined;
  return raw?.affectedRows ?? 0;
}
