/**
 * Java `LocalDateTime` 在 Excel 写出中的几个换算：墙上时间的各分量、`LocalDateTime#toString`（列宽按它计）与 POI 5.5.1
 * `DateUtil.getExcelDate` 的序列值（Fesod 把 `LocalDateTime` 直接交给 POI，与时区无关）。
 */

/** 墙上时间（服务端时区的本地时间）。库里的 datetime 是秒精度，nano 只在有毫秒时不为 0。 */
export interface LocalDateTime {
  readonly year: number;
  readonly month: number;
  readonly day: number;
  readonly hour: number;
  readonly minute: number;
  readonly second: number;
  readonly nano: number;
}

/** 取墙上时间文本的时钟：`ZoneClock#format` 返回 `yyyy-MM-dd HH:mm:ss.SSS`（服务端时区）。 */
export interface WallClock {
  format(date: Date): string;
}

const WALL_TEXT = /^(\d{4,})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?$/;

/** `yyyy-MM-dd HH:mm:ss[.SSS]` 转 LocalDateTime；格式不对时抛错。 */
export function parseWallTime(text: string): LocalDateTime {
  const match = WALL_TEXT.exec(text);
  if (match === null) {
    throw new Error(`无法解析的墙上时间：${text}`);
  }
  const [, year, month, day, hour, minute, second, fraction] = match;
  return {
    year: Number(year),
    month: Number(month),
    day: Number(day),
    hour: Number(hour),
    minute: Number(minute),
    second: Number(second),
    nano: fraction === undefined ? 0 : Number(fraction.padEnd(9, '0')),
  };
}

/** 一个时刻在服务端时区的墙上时间（Java 里 DO 的 `LocalDateTime` 字段）。 */
export function localDateTimeOf(date: Date, clock: WallClock): LocalDateTime {
  return parseWallTime(clock.format(date));
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

/** `LocalDateTime#toString`：秒与纳秒都为 0 时省略秒，纳秒按 3、6、9 位输出。 */
export function javaLocalDateTimeToString(value: LocalDateTime): string {
  const year = value.year >= 0 && value.year <= 9999 ? String(value.year).padStart(4, '0') : String(value.year);
  let text = `${year}-${pad2(value.month)}-${pad2(value.day)}T${pad2(value.hour)}:${pad2(value.minute)}`;
  if (value.second === 0 && value.nano === 0) {
    return text;
  }
  text += `:${pad2(value.second)}`;
  const { nano } = value;
  if (nano === 0) {
    return text;
  }
  if (nano % 1_000_000 === 0) {
    return `${text}.${String(nano / 1_000_000).padStart(3, '0')}`;
  }
  if (nano % 1_000 === 0) {
    return `${text}.${String(nano / 1_000).padStart(6, '0')}`;
  }
  return `${text}.${String(nano).padStart(9, '0')}`;
}

const DAY_MILLIS = 86_400_000;
const BASE_1899_12_31 = Date.UTC(1899, 11, 31);

/**
 * POI 5.5.1 `DateUtil.getExcelDate`（1900 日期系统）：1900 年以前（1899-12-31 除外）为 -1；否则 当天毫秒 / 86400000 加上
 * 自 1899-12-31 起的天数，结果不小于 60 再加 1（Excel 把 1900 当闰年）。运算顺序与 POI 相同才逐位相同
 * （nodejs/AGENTS.md 第 11 节 Excel 选型证据）。
 */
export function poiExcelSerial(value: LocalDateTime): number {
  const { year, month, day, hour, minute, second } = value;
  if (year < 1900 && !(year === 1899 && month === 12 && day === 31)) {
    return -1;
  }
  const millis = Math.trunc(value.nano / 1_000_000);
  const fraction = (((hour * 60.0 + minute) * 60.0 + second) * 1000.0 + millis) / DAY_MILLIS;
  let serial = fraction + (Date.UTC(year, month - 1, day) - BASE_1899_12_31) / DAY_MILLIS;
  if (serial >= 60) {
    serial += 1;
  }
  return serial;
}
