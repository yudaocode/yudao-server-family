/**
 * 各数据库写法不同的 SQL 片段（同 Java SqlDialectUtils、DbTypeEnum，Go framework/db/dialect.go）。
 * 表名、列名要么是代码里的常量，要么是经 quoteIdentifier 加引号的表结构标识符（代码生成物取自表结构的列名）；值一律绑定参数。
 */
import type { EntityManager } from 'typeorm';

import { isPostgres, isSqlServer } from './columns.js';

/**
 * MyBatisUtils#findInSet：逗号分隔的列表列 column 是否含参数 `:valueParam`。MySQL 为 `FIND_IN_SET(…) <> 0`；
 * PostgreSQL、SQL Server 没有 FIND_IN_SET，用 DbTypeEnum 的 POSITION、CHARINDEX 模板，两侧补逗号避免 1 匹配 11。
 * 参数或列为 NULL 时都不匹配。
 */
export function findInSet(manager: EntityManager, valueParam: string, column: string): string {
  if (isSqlServer(manager)) {
    return `CHARINDEX(',' + CAST(:${valueParam} AS NVARCHAR(255)) + ',', ',' + ${column} + ',') > 0`;
  }
  return isPostgres(manager)
    ? `POSITION(',' || CAST(:${valueParam} AS VARCHAR) || ',' IN ',' || ${column} || ',') > 0`
    : `FIND_IN_SET(:${valueParam}, ${column}) <> 0`;
}

/**
 * 标识符（代码生成物里取自表结构的列名，可能是保留字或带特殊字符）加引号：MySQL 反引号，PostgreSQL、SQL Server 双引号，名字里的
 * 同一种引号写两次。PostgreSQL 加了引号就区分大小写，按表结构里的原名（导入表时从 information_schema 读到的名字）。
 */
export function quoteIdentifier(manager: EntityManager, name: string): string {
  return isPostgres(manager) || isSqlServer(manager) ? `"${name.replaceAll('"', '""')}"` : `\`${name.replaceAll('`', '``')}\``;
}

/** 别名限定的列：`别名.<加引号的列名>`。别名只能是代码里的常量。 */
export function qualifiedColumn(manager: EntityManager, alias: string, column: string): string {
  return `${alias}.${quoteIdentifier(manager, column)}`;
}

/** 投影：每列 `别名.<列> AS <列>`，getRawMany 读出的键为原列名。 */
export function selectColumnsAs(manager: EntityManager, alias: string, columns: readonly string[]): string[] {
  return columns.map((column) => `${qualifiedColumn(manager, alias, column)} AS ${quoteIdentifier(manager, column)}`);
}
