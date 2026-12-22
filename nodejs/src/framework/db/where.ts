/**
 * 查询条件与分页，对应 yudao LambdaQueryWrapperX 的 xxxIfPresent 与 BaseMapperX#selectPage（MyBatis-Plus 分页插件）。
 * 参数名统一由 `param()` 生成，同一条查询里多次加条件不会撞名。
 */
import type { ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import { SystemError } from '../common/exception/service-exception.js';
import { hasText } from '../common/util/string/string.js';
import type { TimeRange } from '../web/binding/request-params.js';
import type { PageParam } from '../common/pojo/page-param.js';
import { PAGE_SIZE_NONE } from '../common/pojo/page-param.js';
import { sqlValue, toBigInt } from './columns.js';
import { DbType } from './enums/db-type.js';
import type { PageResult } from '../common/pojo/page-result.js';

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

/**
 * 代码生成物里 DATE 列（`LocalDate`）的 LIKE 条件，由 Node 自己定义。
 *
 * 固定 Java 9be291b8 的 pageReqVO.vm 只给 BETWEEN 生成数组，LIKE 的字段仍是不带注解的 `LocalDate`。mapper.vm 生成的
 * `likeIfPresent` 只收 String，生成物编译不过，所以 Java 没有可对照的数据库结果，Java 只对照到 MVC 绑定与 400 文案。
 *
 * 做法：值已由 `QueryBinder#localDate` 绑定成 `yyyy-MM-dd`。列按方言显式格式化成同样的文本，再做 `LIKE '%值%'`：
 * MySQL 用 `DATE_FORMAT(列, '%Y-%m-%d')`，PostgreSQL 用 `to_char(列, 'YYYY-MM-DD')`，SQL Server 用 `CONVERT(…, 23)`。这样不受会话的日期样式影响。
 * 绑定后的值只含数字和 `-`，没有 LIKE 通配符。效果等同按天相等；列为 NULL 时不命中。
 */
export function localDateLikeIfPresent<Q extends Query>(query: Q, column: string, value: string | null): Q {
  if (value === null || value === '') {
    return query;
  }
  const name = param();
  query.andWhere(`${dateText(query, column)} LIKE :${name}`, { [name]: `%${value}%` });
  return query;
}

/** DATE 列格式化成 `yyyy-MM-dd`。 */
function dateText(query: Query, column: string): string {
  switch (query.connection.options.type) {
    case DbType.POSTGRE_SQL:
      return `to_char(${column}, 'YYYY-MM-DD')`;
    case DbType.SQL_SERVER:
      return `CONVERT(VARCHAR(10), ${column}, 23)`;
    default:
      return `DATE_FORMAT(${column}, '%Y-%m-%d')`;
  }
}

/** datetime 列格式化到微秒：`yyyy-MM-dd HH:mm:ss.SSSSSS`。 */
function dateTimeText(query: Query, column: string): string {
  switch (query.connection.options.type) {
    case DbType.POSTGRE_SQL:
      return `to_char(${column}, 'YYYY-MM-DD HH24:MI:SS.US')`;
    case DbType.SQL_SERVER:
      return `CONVERT(VARCHAR(26), CAST(${column} AS DATETIME2(6)), 121)`;
    default:
      return `DATE_FORMAT(${column}, '%Y-%m-%d %H:%i:%s.%f')`;
  }
}

/**
 * 代码生成物里 datetime 列（`LocalDateTime`）的 LIKE 条件，由 Node 自己定义；Java 的边界同 {@link localDateLikeIfPresent}，
 * 生成的 Mapper 同样编译不过（`likeIfPresent` 收不了 LocalDateTime）。
 *
 * 做法：值已由 `QueryBinder#localDateTime` 绑定成本地时间文本，再由 {@link localDateTimeLikeText} 规整，例如
 * `2000-01-02 12:00:00` 或 `2000-01-02 12:00:00.5`。列按方言显式格式化到微秒：
 * MySQL 用 `DATE_FORMAT(列, '%Y-%m-%d %H:%i:%s.%f')`，PostgreSQL 用 `to_char(列, 'YYYY-MM-DD HH24:MI:SS.US')`，
 * SQL Server 用 `CONVERT(…, 121)`。
 * 格式化不受列的小数位数和会话设置影响，按服务时区的墙上时间比较，不做时区换算，同 compareIfPresent 对 datetime 的处理。
 *
 * 文本包含即命中，所以：
 * - `12:00:00` 命中这一秒内的任意小数；`12:00:00.5` 命中 `.5xxxxx`。
 * - 超过微秒的非零小数不会命中，库里存不下那么高的精度。
 */
export function localDateTimeLikeIfPresent<Q extends Query>(query: Q, column: string, value: string | null): Q {
  if (value === null || value === '') {
    return query;
  }
  const name = param();
  query.andWhere(`${dateTimeText(query, column)} LIKE :${name}`, { [name]: `%${localDateTimeLikeText(value)}%` });
  return query;
}

/**
 * {@link localDateTimeLikeIfPresent} 的值。小数部分去掉末尾的 0，全为 0 时连小数点一起去掉。
 * 例：`2000-01-02 12:00:00.500` 得 `2000-01-02 12:00:00.5`，`2000-01-02 12:00:00.000` 得 `2000-01-02 12:00:00`。
 */
export function localDateTimeLikeText(value: string): string {
  const dot = value.indexOf('.');
  if (dot < 0) {
    return value;
  }
  const fraction = value.slice(dot + 1).replace(/0+$/, '');
  return fraction === '' ? value.slice(0, dot) : `${value.slice(0, dot)}.${fraction}`;
}

/**
 * 给查到的行加锁：share 为 FOR SHARE，update 为 FOR UPDATE。SQL Server 的更新锁（UPDLOCK）与共享锁相容，两边会同时通过检查，所以
 * share 也加更新锁：更新锁之间互斥，不挡普通读。
 */
export function lockRows(query: SelectQueryBuilder<ObjectLiteral>, mode: 'share' | 'update'): SelectQueryBuilder<ObjectLiteral> {
  const shared = mode === 'share' && query.connection.options.type !== DbType.SQL_SERVER;
  return query.setLock(shared ? 'pessimistic_read' : 'pessimistic_write');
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
 * （代码生成的 `!=` 条件）。PostgreSQL 为 `CAST(column AS jsonb) @> 单元素数组`；SQL Server 用 OPENJSON 展开后按成员类型与文本比较。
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
  if (query.connection.options.type === DbType.POSTGRE_SQL) {
    // 数值同 SqlDialectUtils#jsonArrayContains 的 PostgreSQL 片段（参数先转 BIGINT，拼成单元素 JSON 数组按数字匹配）；
    // 文本、布尔按 jsonb_build_array 拼成同类型的单元素数组（对应 MySQL 的 JSON_ARRAY(值)）
    const item = numeric
      ? `CAST(CONCAT('[', CAST(CAST(:${name} AS BIGINT) AS TEXT), ']') AS jsonb)`
      : `jsonb_build_array(CAST(:${name} AS ${typeof value === 'boolean' ? 'BOOLEAN' : 'TEXT'}))`;
    query.andWhere(`${negate ? 'NOT ' : ''}(CAST(${column} AS jsonb) @> ${item})`, { [name]: sqlValue(value) });
    return query;
  }
  if (query.connection.options.type === DbType.SQL_SERVER) {
    // OPENJSON 的 type：1 文本、2 数值、3 布尔。列为 NULL 时取反也不命中，同其它数据库
    const type = numeric ? 2 : typeof value === 'boolean' ? 3 : 1;
    query.andWhere(
      `(${column} IS NOT NULL AND ${negate ? 'NOT ' : ''}EXISTS (SELECT 1 FROM OPENJSON(${column}) j WHERE j.[type] = ${type} AND j.[value] = :${name}))`,
      { [name]: String(value) },
    );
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
