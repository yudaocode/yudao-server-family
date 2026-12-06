/**
 * 启动时只读检查所需的表和列（根规范第 5 节）：不建表、不改表，缺失时启动失败并列出缺项。
 */
import type { DataSource } from 'typeorm';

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
  const rows: Array<{ tableName: string; columnName: string }> = await dataSource
    .createQueryBuilder()
    .select(['c.TABLE_NAME AS tableName', 'c.COLUMN_NAME AS columnName'])
    .from('information_schema.COLUMNS', 'c')
    .where('c.TABLE_SCHEMA = DATABASE()')
    .andWhere('c.TABLE_NAME IN (:...tables)', { tables })
    .getRawMany();
  const present = new Map<string, Set<string>>();
  for (const row of rows) {
    const columns = present.get(row.tableName) ?? new Set<string>();
    columns.add(row.columnName.toLowerCase());
    present.set(row.tableName, columns);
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
