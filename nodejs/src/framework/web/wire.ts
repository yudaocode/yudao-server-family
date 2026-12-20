/**
 * 响应的线格式（根规范第 4 节）：
 *   - Java Long 在本实现里一律用 bigint：严格落在 ±9007199254740991 之间输出数字，等于边界或超出输出字符串
 *     （yudao NumberSerializer）。bigint 不能直接交给 JSON.stringify，这里先转好。
 *   - LocalDateTime 用 Date 表示，输出毫秒时间戳。
 *   - LocalDate（DATE 列）用 framework/common/util/date 的 LocalDate 表示，输出 [年, 月, 日]（LocalDateSerializer），与时区无关。
 *   - undefined 输出 null（JSON.stringify 会丢掉值为 undefined 的字段，Java 没有配置省略空值）。
 *   - 对象按字段声明（插入）顺序输出，空数组照常输出 []。
 */
import { LocalDate } from '../common/util/date/local-date.js';

/** JavaScript 安全整数上界，即 Java NumberSerializer 的 MAX_SAFE_INTEGER。 */
export const MAX_SAFE_LONG = 9007199254740991n;

/** NumberSerializer：开区间 (-2^53+1, 2^53-1) 内输出数字，其余输出字符串。 */
export function longToWire(value: bigint): number | string {
  if (value > -MAX_SAFE_LONG && value < MAX_SAFE_LONG) {
    return Number(value);
  }
  return value.toString();
}

export type WireValue = null | boolean | number | string | WireValue[] | { [key: string]: WireValue };

/** 把响应对象转成可以直接 JSON.stringify 的值。 */
export function toWire(value: unknown): WireValue {
  if (value === undefined || value === null) {
    return null;
  }
  switch (typeof value) {
    case 'bigint':
      return longToWire(value);
    case 'number':
    case 'string':
    case 'boolean':
      return value;
    case 'object':
      break;
    default:
      throw new TypeError(`响应里不能有 ${typeof value} 类型的值`);
  }
  if (value instanceof Date) {
    return value.getTime();
  }
  if (value instanceof LocalDate) {
    return value.toWire();
  }
  if (Array.isArray(value)) {
    return value.map((item) => toWire(item));
  }
  if (value instanceof Set) {
    return [...value].map((item) => toWire(item));
  }
  const result: { [key: string]: WireValue } = {};
  for (const [key, item] of Object.entries(value)) {
    result[key] = toWire(item);
  }
  return result;
}

/** CommonResult：{code, data, msg}，成功时 code 为 0、msg 为空串。 */
export interface CommonResult<T> {
  code: number;
  data: T | null;
  msg: string;
}

export function success<T>(data: T): CommonResult<T> {
  return { code: 0, data, msg: '' };
}

export function error(code: number, msg: string): CommonResult<null> {
  return { code, data: null, msg };
}
