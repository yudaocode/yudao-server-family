/**
 * Redis 监控信息的组装（Java RedisController#getRedisMonitorInfo、RedisConvert#build）。
 */
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { loadProperties, type PropertyEntry } from '../../framework/common/util/properties/properties.js';
import type { RedisClient } from '../../framework/redis/redis.js';

/** RedisMonitorRespVO.CommandStat。 */
export interface CommandStat {
  command: string;
  calls: bigint;
  usec: bigint;
}

/**
 * RedisMonitorRespVO（字段顺序 info、dbSize、commandStats）。info 是 Properties：键值都是字符串，按底层
 * ConcurrentHashMap 的遍历顺序输出。Redis INFO 的键都是标识符，没有数组下标形式的键，普通对象能保持这个顺序。
 */
export interface RedisMonitorRespVO {
  info: Record<string, string>;
  dbSize: bigint;
  commandStats: CommandStat[];
}

/** 依次执行 INFO、DBSIZE、INFO commandstats（Spring Data Redis 把 INFO 的文本按 Properties#load 解析），任何一步失败按系统异常。 */
export async function getMonitorInfo(redis: RedisClient): Promise<RedisMonitorRespVO> {
  const info = loadProperties(await redis.info());
  const dbSize = BigInt(await redis.dbSize());
  const stats = loadProperties(await redis.info('commandstats'));
  const result: Record<string, string> = {};
  for (const { key, value } of info) {
    result[key] = value;
  }
  return { info: result, dbSize, commandStats: buildCommandStats(stats) };
}

/**
 * RedisConvert#build：按 Properties 的遍历顺序，command 取键里 `cmdstat_` 之后的部分（没有时为空串），calls、usec 取值里
 * `calls=`、`usec=` 到其后第一个逗号之间的文本按 Long#valueOf 解析；取不到或不是整数时 NumberFormatException，按系统异常。
 */
export function buildCommandStats(stats: readonly PropertyEntry[]): CommandStat[] {
  return stats.map(({ key, value }) => ({
    command: subAfter(key, 'cmdstat_'),
    calls: longValueOf(subBetween(value, 'calls=', ',')),
    usec: longValueOf(subBetween(value, 'usec=', ',')),
  }));
}

/** hutool StrUtil#subAfter(str, separator, false)：第一次出现之后的部分，找不到为空串。 */
function subAfter(text: string, separator: string): string {
  const pos = text.indexOf(separator);
  return pos < 0 ? '' : text.slice(pos + separator.length);
}

/** hutool StrUtil#subBetween：before 第一次出现之后、到其后第一个 after 之前；任一找不到为 null。 */
function subBetween(text: string, before: string, after: string): string | null {
  const start = text.indexOf(before);
  if (start < 0) {
    return null;
  }
  const rest = text.slice(start + before.length);
  const end = rest.indexOf(after);
  return end < 0 ? null : rest.slice(0, end);
}

const LONG_MIN = -(2n ** 63n);
const LONG_MAX = 2n ** 63n - 1n;

/** Long#valueOf(String)：可带 +、- 号的十进制，溢出或含其它字符时 NumberFormatException（Redis 统计只有 ASCII 数字）。 */
function longValueOf(text: string | null): bigint {
  if (text === null) {
    throw new SystemError('NumberFormatException: Cannot parse null string: null');
  }
  if (/^[+-]?\d+$/.test(text)) {
    const value = BigInt(text);
    if (value >= LONG_MIN && value <= LONG_MAX) {
      return value;
    }
  }
  throw new SystemError(`NumberFormatException: For input string: "${text}"`);
}
