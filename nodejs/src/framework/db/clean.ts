/**
 * 清理任务的批量物理删除（同 Go framework/db/clean.go）：Java 各清理方法（cleanJobLog、cleanAccessLog、cleanErrorLog、
 * cleanAccessToken、cleanRefreshToken）按 SqlDialectUtils#deleteBatchByLessThan 循环删除。
 */
import type { EntityManager } from 'typeorm';

import { affectedRows, isPostgres, isSqlServer } from './columns.js';
import type { ZoneClock } from './zone-clock.js';

/** 最多删除的批数（Java 循环上限 Short.MAX_VALUE）。 */
const MAX_BATCHES = 32_767;

/**
 * 删除 column 早于截止值（{@link cleanCutoff}）的行，每批 deleteLimit 行，一批不足 deleteLimit 时结束，返回删除的行数。
 * 物理删除、不看 deleted 与租户（清理任务标注 @TenantIgnore）。table、column 只能是代码里的常量。
 */
export async function cleanBefore(
  manager: EntityManager,
  clock: ZoneClock,
  table: string,
  column: string,
  exceedDay: number,
  deleteLimit: number,
): Promise<number> {
  const expireDate = cleanCutoff(clock, new Date(), exceedDay);
  // SqlDialectUtils#deleteBatchByLessThan：PostgreSQL 的 DELETE 不支持 LIMIT，按主键 id 的子查询选出一批；SQL Server 用 TOP
  const sql = isPostgres(manager)
    ? `DELETE FROM ${table} WHERE id IN (SELECT id FROM ${table} WHERE ${column} < $1 LIMIT $2)`
    : isSqlServer(manager)
      ? `DELETE FROM ${table} WHERE id IN (SELECT TOP (@1) id FROM ${table} WHERE ${column} < @0)`
      : `DELETE FROM ${table} WHERE ${column} < ? LIMIT ?`;
  let count = 0;
  for (let batch = 0; batch < MAX_BATCHES; batch++) {
    const result: unknown = await manager.query(sql, [expireDate, deleteLimit]);
    const deleted = affectedRows({ raw: result });
    count += deleted;
    if (deleted < deleteLimit) {
      break;
    }
  }
  return count;
}

/**
 * Java `LocalDateTime.now().minusDays(exceedDay)`：取 now 在服务端时区的墙上日期时间，按日历减天数、保留墙上时刻，不再经过
 * 时区规则（夏令时跳过与重复的时刻照样保留）。结果是本地时间文本（毫秒精度，Java 为微秒），与列的墙上值比较。
 */
export function cleanCutoff(clock: ZoneClock, now: Date, exceedDay: number): string {
  const match = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})$/.exec(clock.format(now));
  if (!match) {
    throw new Error('无法换算清理的截止时间');
  }
  const [, y, mo, d, h, mi, s, ms] = match.map(Number) as number[];
  const cutoff = new Date(0);
  cutoff.setUTCFullYear(y as number, (mo as number) - 1, (d as number) - exceedDay);
  cutoff.setUTCHours(h as number, mi as number, s as number, ms as number);
  return cutoff.toISOString().slice(0, 23).replace('T', ' ');
}
