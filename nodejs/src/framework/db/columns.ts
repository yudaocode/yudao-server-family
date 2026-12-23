/**
 * 与业务表无关的列与方言辅助：bigint、bit(1)、逻辑删除、审计字段。业务 SQL 留在各功能的 repository 里。
 */
import type { EntityManager, ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import { SystemError } from '../common/exception/service-exception.js';
import { LocalDate } from '../common/util/date/local-date.js';
import { DbType } from './enums/db-type.js';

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

/**
 * `Set<Long>` + JacksonTypeHandler 的列（库里存 JSON 数组文本，如 `[1,2]`）：NULL 与空白文本读成 null
 * （AbstractJsonTypeHandler 对 isBlank 的文本返回 null），`[]` 读成空集合；去重保持首次出现的顺序。
 * 不是 JSON 数组时抛错。大整数不经 JSON.parse 的 number，按文本逐项转成 bigint。
 */
export function parseLongSet(value: unknown): bigint[] | null {
  const ids = parseNullableLongSet(value);
  if (ids !== null && ids.includes(null)) {
    throw new TypeError('Set<Long> 列的成员不是整数：null');
  }
  return ids as bigint[] | null;
}

/**
 * 同 parseLongSet，但保留 JSON 的 null 成员（Java 的 `Set<Long>` 能存 null，JacksonTypeHandler 会写出 `[null]`、
 * `[139,null]`）。用于读取 Java 写入的历史行：展示时原样返回 null 成员，参与条件与授权时用 {@link nonNullIds} 去掉。
 */
export function parseNullableLongSet(value: unknown): Array<bigint | null> | null {
  if (value === null || value === undefined) {
    return null;
  }
  const text = Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
  if (text.trim() === '') {
    return null;
  }
  const parsed: unknown = JSON.parse(text);
  if (!Array.isArray(parsed)) {
    throw new TypeError('Set<Long> 列不是 JSON 数组');
  }
  const items = text.trim().slice(1, -1).trim();
  if (items === '') {
    return [];
  }
  const ids = items.split(',').map((item) => {
    const token = item.trim().replace(/^"(.*)"$/, '$1');
    if (token === 'null') {
      return null;
    }
    if (!/^-?\d+$/.test(token)) {
      throw new TypeError(`Set<Long> 列的成员不是整数：${token}`);
    }
    return BigInt(token);
  });
  return [...new Set(ids)];
}

/** 可空列：值为 NULL 时为 null，否则按 convert 转换。 */
export function nullableOf<T>(value: unknown, convert: (value: unknown) => T): T | null {
  return value === null || value === undefined ? null : convert(value);
}

/**
 * DATE 列（Java LocalDate）：数据源开了 dateStrings，mysql2 读出 `yyyy-MM-dd` 原文，直接取年月日，不经时区换算。零日期等
 * 不是合法日期的原文抛错。
 */
export function toLocalDate(value: unknown): LocalDate {
  const date = typeof value === 'string' ? LocalDate.parse(value) : null;
  if (date === null) {
    throw new TypeError(`无法转成 LocalDate 的列值：${String(value)}`);
  }
  return date;
}

/**
 * `List<X>` + JacksonTypeHandler 的列（代码生成的多选字段，库里存 JSON 数组文本）：NULL 与空白文本读成 null，不是 JSON
 * 数组时抛错。成员按 convert 转换，数字另给出 JSON 原文（大整数不经 number 丢失精度）；不去重。
 */
function parseJsonList<T>(value: unknown, convert: (item: unknown, source: string | undefined) => T): T[] | null {
  if (value === null || value === undefined) {
    return null;
  }
  const text = Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
  if (text.trim() === '') {
    return null;
  }
  const sources = new Map<number, string>();
  const parsed: unknown = JSON.parse(text, function (this: unknown, key: string, item: unknown, context?: { source?: string }) {
    if (Array.isArray(this) && typeof item === 'number' && context?.source !== undefined) {
      sources.set(Number(key), context.source);
    }
    return item;
  });
  if (!Array.isArray(parsed)) {
    throw new TypeError('JSON 列表列不是 JSON 数组');
  }
  return parsed.map((item: unknown, index) => convert(item, sources.get(index)));
}

/** `List<String>` 的 JSON 列：成员为 null 时保留。 */
export function toStringListOrNull(value: unknown): Array<string | null> | null {
  return parseJsonList(value, (item) => (item === null ? null : String(item)));
}

/** `List<Integer>` 的 JSON 列。 */
export function toIntListOrNull(value: unknown): number[] | null {
  return parseJsonList(value, (item) => toInt(item));
}

/** `List<Long>` 的 JSON 列：整数按 JSON 原文转成 bigint。 */
export function toLongListOrNull(value: unknown): bigint[] | null {
  return parseJsonList(value, (item, source) => toBigInt(source ?? item));
}

/** 多选字段写入库的 JSON 数组文本（bigint 按十进制数字写出）；null 仍为 null。 */
export function jsonArrayText(values: ReadonlyArray<string | number | bigint | null> | null): string | null {
  if (values === null) {
    return null;
  }
  return `[${values.map((item) => (typeof item === 'bigint' ? item.toString() : JSON.stringify(item))).join(',')}]`;
}

/** 去掉 null 成员（历史 `Set<Long>` 里的 null 不对应任何编号，Java 的 IN 条件与 contains 也匹配不到）。 */
export function nonNullIds(ids: ReadonlyArray<bigint | null> | null): bigint[] {
  return (ids ?? []).filter((id): id is bigint => id !== null);
}

/** MyBatis-Plus selectOne：没有行为 null，多于一行按系统异常（Java TooManyResultsException）。查询要取 2 行。 */
export function onlyRow<T>(rows: readonly T[], what: string): T | null {
  if (rows.length > 1) {
    throw new SystemError(`${what} 查到多行（TooManyResultsException）`);
  }
  return rows[0] ?? null;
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
 * 审计字段（DefaultDBFieldHandler）：creator、updater 取本次请求的登录用户；匿名请求写 SQL NULL。BaseDO 的这两个字段
 * 标注 `fill = INSERT / INSERT_UPDATE`，MyBatis-Plus 的 insert 与 updateById 对填充字段不做非空判断，为 null 时照样写入
 * NULL，不取列默认值（Java 9be291b8 双库实跑：匿名登录的登录日志、令牌两列都是 NULL）。
 */
export function auditColumns(operator: bigint | null): Record<string, string | null> {
  const value = operator === null ? null : operator.toString();
  return { creator: value, updater: value };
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

/** {@link insertRow} 在发出 INSERT 之前确定的主键，null 为还不知道（MySQL 自增，或取序列值之前就出错）。 */
export interface InsertKey {
  id: bigint | null;
}

/**
 * 插入一行，列出要写的列，返回这一行实际的主键。table 只能是代码里的常量。
 *
 * - MySQL：主键是自增列；values 带 id 时照写（Java 自增主键非 null 时写入该列）并返回它，否则返回自增值；
 * - SQL Server：主键是 IDENTITY 列，取 OUTPUT 的值；values 带 id 时照写，数据库按 IDENTITY_INSERT 为 OFF 报错（同 Java）；
 * - PostgreSQL：表没有默认值，照 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（MyBatis SelectKeyGenerator 插入前
 *   无条件覆盖主键）先取序列的 nextval 写入 id，values 里的 id 不生效（同 Go `db.InsertRow`）。序列见 {@link sequenceOf}。
 *
 * key 不为空时，在发出 INSERT 之前写入这一行将用的主键（PostgreSQL 的序列值，MySQL 上 values 带的 id；MySQL 自增时为 null）。
 * INSERT 出错而提交与否不确定时，调用方按它重读本次写入的行，不能按 values.id（PostgreSQL 上不是实际主键）。
 */
export async function insertRow(
  manager: EntityManager,
  table: string,
  values: Record<string, unknown>,
  key?: InsertKey,
): Promise<bigint> {
  const converted: Record<string, unknown> = {};
  for (const [column, value] of Object.entries(values)) {
    converted[column] = sqlValue(value);
  }
  let id: bigint | null = null;
  if (isPostgres(manager)) {
    const rows = (await manager.query('SELECT nextval($1::regclass) AS id', [sequenceOf(table)])) as Array<{ id: unknown }>;
    id = toBigInt(rows[0]?.id);
    converted.id = id.toString();
  }
  if (key !== undefined) {
    key.id = id ?? (values.id !== undefined && values.id !== null ? toBigInt(values.id) : null);
  }
  const insert = manager.createQueryBuilder().insert().into(table, Object.keys(converted)).values(converted);
  if (isSqlServer(manager)) {
    const { raw } = await insert.returning('INSERTED.id').execute();
    return toBigInt((raw as Array<{ id: unknown }>)[0]?.id);
  }
  const result = await insert.execute();
  if (id !== null) {
    return id;
  }
  if (values.id !== undefined && values.id !== null) {
    const explicit = toBigInt(values.id);
    if (explicit < 0n) {
      // 显式写入负数主键后，MySQL 在 OK 包里回报该值，Connector/J 按 BIGINT UNSIGNED 读成 2^64 + id，MyBatis 回填 Long
      // 越界抛异常（系统异常）。行已写入：没有事务时保留，有事务时随事务回滚（Java 9be291b + MySQL 8.4 实跑）
      throw new SystemError(`MySQL 回填的主键 ${(explicit + (1n << 64n)).toString()} 超出 Long 范围`);
    }
    return explicit;
  }
  const raw = result.raw as { insertId?: unknown } | undefined;
  return toBigInt(raw?.insertId);
}

/**
 * 实体的 `@KeySequence` 不是「<表名>_seq」的表（Java 9be291b 的 OAuth2RefreshTokenDO 与访问令牌共用
 * `system_oauth2_access_token_seq`，同 Go `db.sequenceOverrides`）。
 */
const SEQUENCE_OVERRIDES: Readonly<Record<string, string>> = {
  system_oauth2_refresh_token: 'system_oauth2_access_token_seq',
};

/** PostgreSQL 上表的主键序列。 */
export function sequenceOf(table: string): string {
  return SEQUENCE_OVERRIDES[table] ?? `${table}_seq`;
}

/** 连接的方言是否为 PostgreSQL（由主库地址的协议决定，见 database.ts）。 */
export function isPostgres(manager: EntityManager): boolean {
  return manager.connection.options.type === DbType.POSTGRE_SQL;
}

/** 连接的方言是否为 SQL Server。 */
export function isSqlServer(manager: EntityManager): boolean {
  return manager.connection.options.type === DbType.SQL_SERVER;
}

/**
 * 插入时的审计字段（DefaultDBFieldHandler#insertFill）：create_time、update_time 取服务端时区的当前时间；
 * creator、updater 为登录用户，匿名为 NULL（见 auditColumns）。
 */
export function insertAudit(now: string, operator: bigint | null): Record<string, string | null> {
  return { create_time: now, update_time: now, ...auditColumns(operator) };
}

/**
 * 按实体更新、按主键逻辑删除时的审计字段（DefaultDBFieldHandler#updateFill，updateById、deleteById、deleteByIds）：
 * update_time 与 updater，匿名请求的 updater 写 NULL（填充字段不做非空判断）。`update(null, Wrapper)`、`delete(Wrapper)`
 * 不填充，调用处不要用它。
 */
export function updateAudit(now: string, operator: bigint | null): Record<string, string | null> {
  return { update_time: now, updater: operator === null ? null : operator.toString() };
}

/**
 * 创建请求里的 id（Java `BeanUtils.toBean` 后 insert：MyBatis-Plus 自增主键不为 null 时写入该列，主键冲突按系统异常）。
 * null 或 0 时不写，由数据库自增（0 在 MySQL 默认 sql_mode 下同样取自增值，MyBatis 回填自增值）。
 */
export function putRequestedId(values: Record<string, unknown>, id: bigint | null): void {
  if (id !== null && id !== 0n) {
    values.id = id;
  }
}

/**
 * 新行的编号：{@link insertRow} 已返回实际写入的主键（MySQL 请求指定了 id 时为该值，PostgreSQL 为序列值），requested
 * 只为保持调用处（含代码生成物）的写法。
 */
export function insertedId(_requested: bigint | null, generated: bigint): bigint {
  return generated;
}

/** 值不为 null 时放进待更新的列（MyBatis-Plus updateById 默认跳过 null 字段）。 */
export function setIfNotNull(values: Record<string, unknown>, column: string, value: unknown): void {
  if (value !== null && value !== undefined) {
    values[column] = value;
  }
}

/** 执行 UPDATE：值经 sqlValue 转换，返回影响的行数。 */
export async function executeUpdate(
  query: UpdateQueryBuilder<ObjectLiteral>,
  values: Record<string, unknown>,
): Promise<number> {
  const converted: Record<string, unknown> = {};
  for (const [column, value] of Object.entries(values)) {
    converted[column] = sqlValue(value);
  }
  return affectedRows(await query.set(converted).execute());
}

/**
 * 逻辑删除：只改未删除的行，返回影响的行数。query 为已加好租户、数据权限与主键条件的 UPDATE。
 *
 * audit 为空时只改 deleted 列（MyBatis-Plus 按条件的逻辑删除 `delete(Wrapper)`，如关系表）。主键删除
 * `deleteById`、`deleteByIds` 对带 updateFill 的实体会一并填充审计列，调用方传 {@link updateAudit} 的结果：
 * update_time 取应用时钟的服务端时区时间（不依赖列的 ON UPDATE CURRENT_TIMESTAMP，数据库时区可能不同），
 * 有登录用户时写 updater。
 */
export async function markDeleted(query: UpdateQueryBuilder<ObjectLiteral>, audit: Record<string, string | null> = {}): Promise<number> {
  return affectedRows(await notDeleted(query).set({ deleted: 1, ...audit }).execute());
}

/** UPDATE/DELETE 影响的行数（mysql2 的 affectedRows；PostgreSQL 原生 query 的 DELETE、UPDATE，SQL Server 的 DELETE 返回 `[rows, rowCount]`）。 */
export function affectedRows(result: { affected?: number | null; raw?: unknown }): number {
  if (typeof result.affected === 'number') {
    return result.affected;
  }
  if (Array.isArray(result.raw) && typeof result.raw[1] === 'number') {
    return result.raw[1];
  }
  const raw = result.raw as { affectedRows?: number } | undefined;
  return raw?.affectedRows ?? 0;
}
