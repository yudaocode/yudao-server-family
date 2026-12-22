/**
 * 启动时只读检查所需的表和列（根规范第 5 节）：不建表、不改表，缺失时启动失败并列出缺项。
 */
import type { DataSource } from 'typeorm';
import { DbType } from './enums/db-type.js';

/** 表名 → 需要的列。 */
export type SchemaRequirements = Readonly<Record<string, readonly string[]>>;

/** 合并多个模块的需求。 */
export function mergeRequirements(...parts: SchemaRequirements[]): Record<string, string[]> {
  const merged: Record<string, string[]> = {};
  for (const part of parts) {
    for (const [table, columns] of Object.entries(part)) {
      const target = (merged[table] ??= []);
      for (const column of columns) {
        if (!target.includes(column)) {
          target.push(column);
        }
      }
    }
  }
  return merged;
}

/** 返回缺失项（`表` 或 `表.列`），全部存在时为空数组。 */
export async function findMissingSchema(dataSource: DataSource, requirements: SchemaRequirements): Promise<string[]> {
  const tables = Object.keys(requirements);
  if (tables.length === 0) {
    return [];
  }
  // PostgreSQL 查当前 search_path 的首个模式（current_schema()），未加引号的别名会被转成小写，这里统一用小写别名
  const { type } = dataSource.options;
  const schema = type === DbType.POSTGRE_SQL ? 'current_schema()' : type === DbType.SQL_SERVER ? 'SCHEMA_NAME()' : 'DATABASE()';
  const rows: Array<{ table_name: string; column_name: string }> = await dataSource
    .createQueryBuilder()
    .select(['c.table_name AS table_name', 'c.column_name AS column_name'])
    .from('information_schema.columns', 'c')
    .where(`c.table_schema = ${schema}`)
    .andWhere('c.table_name IN (:...tables)', { tables })
    .getRawMany();
  const present = new Map<string, Set<string>>();
  for (const row of rows) {
    const columns = present.get(row.table_name) ?? new Set<string>();
    columns.add(row.column_name.toLowerCase());
    present.set(row.table_name, columns);
  }
  const missing: string[] = [];
  for (const [table, columns] of Object.entries(requirements)) {
    const found = present.get(table);
    if (!found) {
      missing.push(table);
      continue;
    }
    for (const column of columns) {
      if (!found.has(column.toLowerCase())) {
        missing.push(`${table}.${column}`);
      }
    }
  }
  return missing;
}
