/**
 * 查询条件与分页，对应 yudao LambdaQueryWrapperX 的 xxxIfPresent 与 BaseMapperX#selectPage（MyBatis-Plus 分页插件）。
 * 参数名统一由 `param()` 生成，同一条查询里多次加条件不会撞名。
 */
import type { ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import { SystemError } from '../exception/service-exception.js';
import { hasText } from '../lang/java-string.js';
import type { PageParam, TimeRange } from '../web/request-params.js';
import { PAGE_SIZE_NONE } from '../web/request-params.js';
import { sqlValue, toBigInt } from './columns.js';

type Query = SelectQueryBuilder<ObjectLiteral> | UpdateQueryBuilder<ObjectLiteral>;

let sequence = 0;

/** 生成不重复的参数名。 */
export function param(prefix = 'p'): string {
  sequence = (sequence + 1) % 1_000_000_000;
  return `${prefix}${sequence}`;
}

/** `column = 值`。 */
export function whereEq<Q extends Query>(query: Q, column: string, value: unknown): Q {
  const name = param();
  query.andWhere(`${column} = :${name}`, { [name]: sqlValue(value) });
  return query;
}

/** `column IN (...)`；空集合时恒假（MyBatis-Plus 的 in 对空集合由调用方先判断，这里保守处理）。 */
export function whereIn<Q extends Query>(query: Q, column: string, values: readonly unknown[]): Q {
  if (values.length === 0) {
    query.andWhere('1 = 0');
    return query;
  }
  const name = param();
  query.andWhere(`${column} IN (:...${name})`, { [name]: sqlValue([...values]) });
  return query;
}

/** likeIfPresent：按 Spring StringUtils.hasText 判断，只有空白字符的值不加条件。 */
export function likeIfPresent<Q extends Query>(query: Q, column: string, value: string | null): Q {
  if (!hasText(value)) {
    return query;
  }
  const name = param();
  query.andWhere(`${column} LIKE :${name}`, { [name]: `%${value}%` });
  return query;
}

/** eqIfPresent：值非 null（字符串还要非空串）时加 `column = 值`。 */
export function eqIfPresent<Q extends Query>(query: Q, column: string, value: string | number | bigint | boolean | null): Q {
  if (value === null || value === '') {
    return query;
  }
  return whereEq(query, column, value);
}

/** neIfPresent、gtIfPresent、geIfPresent、ltIfPresent、leIfPresent：值非 null（字符串还要非空串）时加 `column 运算符 值`。 */
export function compareIfPresent<Q extends Query>(
  query: Q,
  column: string,
  operator: '<>' | '>' | '>=' | '<' | '<=',
  value: string | number | bigint | boolean | null,
): Q {
  if (value === null || value === '') {
    return query;
  }
  const name = param();
  query.andWhere(`${column} ${operator} :${name}`, { [name]: sqlValue(value) });
  return query;
}

/**
 * 多选字段（JSON 数组列）的条件：值非 null（字符串还要非空串）时加 `JSON_CONTAINS(column, JSON_ARRAY(值))`，negate 时取反
 * （代码生成的 `!=` 条件）。PostgreSQL 为 `CAST(column AS jsonb) @> 单元素数组`。
 */
export function jsonContainsIfPresent<Q extends Query>(
  query: Q,
  column: string,
  value: string | number | bigint | boolean | null,
  negate: boolean,
): Q {
  if (value === null || value === '') {
    return query;
  }
  const name = param();
  const numeric = typeof value === 'bigint' || typeof value === 'number';
  if (query.connection.options.type === 'postgres') {
    // 数值同 SqlDialectUtils#jsonArrayContains 的 PostgreSQL 片段（参数先转 BIGINT，拼成单元素 JSON 数组按数字匹配）；
    // 文本、布尔按 jsonb_build_array 拼成同类型的单元素数组（对应 MySQL 的 JSON_ARRAY(值)）
    const item = numeric
      ? `CAST(CONCAT('[', CAST(CAST(:${name} AS BIGINT) AS TEXT), ']') AS jsonb)`
      : `jsonb_build_array(CAST(:${name} AS ${typeof value === 'boolean' ? 'BOOLEAN' : 'TEXT'}))`;
    query.andWhere(`${negate ? 'NOT ' : ''}(CAST(${column} AS jsonb) @> ${item})`, { [name]: sqlValue(value) });
    return query;
  }
  // bigint 经 sqlValue 成为文本：按整数放进数组，JSON_CONTAINS 才能与数字成员相等
  const item = numeric ? `CAST(:${name} AS SIGNED)` : `:${name}`;
  query.andWhere(`${negate ? 'NOT ' : ''}JSON_CONTAINS(${column}, JSON_ARRAY(${item}))`, { [name]: sqlValue(value) });
  return query;
}

/** inIfPresent：集合非空时加 `column IN (...)`。 */
export function inIfPresent<Q extends Query>(query: Q, column: string, values: readonly unknown[] | null): Q {
  if (values === null || values.length === 0) {
    return query;
  }
  return whereIn(query, column, values);
}

/** betweenIfPresent：两端都有时 BETWEEN，只有一端时 >= 或 <=。值为本地时间文本。 */
export function betweenIfPresent<Q extends Query>(query: Q, column: string, range: TimeRange): Q {
  const [from, to] = range;
  if (from !== null && to !== null) {
    const a = param();
    const b = param();
    query.andWhere(`${column} BETWEEN :${a} AND :${b}`, { [a]: from, [b]: to });
  } else if (from !== null) {
    const a = param();
    query.andWhere(`${column} >= :${a}`, { [a]: from });
  } else if (to !== null) {
    const b = param();
    query.andWhere(`${column} <= :${b}`, { [b]: to });
  }
  return query;
}

/** Java PageResult：字段顺序同 Jackson 输出（list、total）。 */
export interface PageResult<T> {
  list: T[];
  total: bigint;
}

/** 排序项：列与方向。 */
export type OrderBy = ReadonlyArray<readonly [string, 'ASC' | 'DESC']>;

/**
 * 分页查询，对应 MyBatis-Plus 分页插件 + BaseMapperX#selectPage：先 COUNT，为 0 时不查列表；PAGE_SIZE_NONE 查全部、
 * 总数取列表长度；pageSize 为 null，或不是 PAGE_SIZE_NONE 时 pageNo 为 null，按系统异常（buildPage 拆箱 NPE，只有
 * 不做 @Valid 校验的接口会遇到）；其它负数的 pageSize 不统计、不加 LIMIT，查全部、总数为 0；pageSize 为 0 时列表为空；
 * pageNo 小于 1 时偏移按 0。
 *
 * build 每次返回一个新的、已加好条件、还没有 select 的查询（计数与列表各用一个）。
 */
export async function selectPage<T>(
  build: () => SelectQueryBuilder<ObjectLiteral>,
  columns: readonly string[],
  order: OrderBy,
  page: PageParam,
  convert: (row: Record<string, unknown>) => T,
): Promise<PageResult<T>> {
  const list = async (offset: number | null, limit: number | null): Promise<T[]> => {
    const query = build().select([...columns]);
    order.forEach(([column, direction], index) => {
      if (index === 0) {
        query.orderBy(column, direction);
      } else {
        query.addOrderBy(column, direction);
      }
    });
    if (limit !== null) {
      query.offset(offset ?? 0).limit(limit);
    }
    const rows = await query.getRawMany<Record<string, unknown>>();
    return rows.map(convert);
  };
  if (page.pageSize === PAGE_SIZE_NONE) {
    const rows = await list(null, null);
    return { list: rows, total: BigInt(rows.length) };
  }
  if (page.pageSize === null || page.pageNo === null) {
    throw new SystemError('分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）');
  }
  if (page.pageSize < 0) {
    return { list: await list(null, null), total: 0n };
  }
  const counted = await build().select('COUNT(*)', 'total').getRawOne<Record<string, unknown>>();
  const total = toBigInt(counted?.total ?? 0);
  if (total === 0n || page.pageSize === 0) {
    return { list: [], total };
  }
  const offset = page.pageNo > 0 ? (page.pageNo - 1) * page.pageSize : 0;
  return { list: await list(offset, page.pageSize), total };
}

/** 计数。 */
export async function selectCount(query: SelectQueryBuilder<ObjectLiteral>): Promise<bigint> {
  const row = await query.select('COUNT(*)', 'total').getRawOne<Record<string, unknown>>();
  return toBigInt(row?.total ?? 0);
}
