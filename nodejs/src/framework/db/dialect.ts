/**
 * MySQL 与 PostgreSQL 写法不同的 SQL 片段（同 Java SqlDialectUtils、DbTypeEnum 的 PostgreSQL 分支，Go framework/db/dialect.go）。
 * 列名、表名只能是代码里的常量，值一律绑定参数。
 */
import type { EntityManager } from 'typeorm';

import { isPostgres } from './columns.js';

/**
 * MyBatisUtils#findInSet：逗号分隔的列表列 column 是否含参数 `:valueParam`。MySQL 为 `FIND_IN_SET(…) <> 0`；
 * PostgreSQL 没有 FIND_IN_SET，用 DbTypeEnum.POSTGRE_SQL 的 POSITION 模板，两侧补逗号避免 1 匹配 11。
 * 参数或列为 NULL 时都不匹配。
 */
export function findInSet(manager: EntityManager, valueParam: string, column: string): string {
  return isPostgres(manager)
    ? `POSITION(',' || CAST(:${valueParam} AS VARCHAR) || ',' IN ',' || ${column} || ',') > 0`
    : `FIND_IN_SET(:${valueParam}, ${column}) <> 0`;
}
