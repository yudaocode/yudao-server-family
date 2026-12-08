/**
 * 按 OpenJDK 17 java.util.GregorianCalendar 的宽松模式与 sun.util.calendar.ZoneInfo 的墙上时间偏移独立实现
 * （同 Go calendar.go，不含 JDK 源码）：set 只记下字段，get、getTimeInMillis 时按全部字段算出时刻（月、日、时、分、
 * 秒溢出时进位），再从时刻回算字段。墙上时间取最后一个「切换时刻 + 切换后偏移 <= 墙上时间」的切换后偏移，
 * 所以夏令时开始时跳过的时刻按切换前的偏移解释（落到切换之后），回拨时重复的时刻取后一次。
 * Quartz 计算的年份都在 1970 之后，不处理儒略历。
 *
 * 时区偏移来自 Intl（ICU 的 tzdata）：按 UTC 年份逐日取样偏移，偏移变化处按秒二分找出切换时刻，结果按时区、
 * 年份缓存。同一天里切换两次又回到原偏移的情形取样不到，tzdata 1970 年之后没有这种切换。
 */

/** Java Calendar 的字段（只列 Quartz CronExpression 用到的）。 */
export const CAL_YEAR = 0;
export const CAL_MONTH = 1;
export const CAL_DAY_OF_MONTH = 2;
export const CAL_HOUR_OF_DAY = 3;
export const CAL_MINUTE = 4;
export const CAL_SECOND = 5;
export const CAL_MILLISECOND = 6;
export const CAL_DAY_OF_WEEK = 7;

const DAY_MILLIS = 86_400_000;
const DAY_MILLIS_BIG = 86_400_000n;
/** 毫秒数按 number 精确计算的上限（加减一天的偏移仍在 2^53 以内）。 */
const SAFE_MILLIS = 2 ** 52;
const SAFE_MILLIS_BIG = 2n ** 52n;
/** 1970-01-01 的固定日编号（Java CalendarUtils：0001-01-01 为 1）。 */
const EPOCH_FIXED_DATE = 719_163;
/** Intl 换算偏移的时刻范围 [1600-01-01, 2500-01-01)，之外见 ZoneOffsets#offsetAt。 */
const MIN_INTL_MILLIS = Date.UTC(1600, 0, 1);
const MAX_INTL_MILLIS = Date.UTC(2500, 0, 1);
/** 公历 400 年周期（146097 天，星期同样循环）。 */
const CYCLE_MILLIS = 146_097 * DAY_MILLIS;

/** 一个 UTC 年份内的偏移：offsets[i] 从 starts[i] 起生效，starts[0] 是该年的开始。 */
interface YearOffsets {
  starts: number[];
  offsets: number[];
}

const LOCAL_TEXT = /^(\d+)\/(\d+)\/(-?\d+), (\d+):(\d+):(\d+)$/;

/** 某个时区的偏移查询（按 UTC 年份缓存切换时刻）。 */
export class ZoneOffsets {
  private static readonly cache = new Map<string, ZoneOffsets>();

  private readonly formatter: Intl.DateTimeFormat;
  private readonly years = new Map<number, YearOffsets>();

  private constructor(readonly timeZone: string) {
    this.formatter = new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric',
    });
  }

  /** 时区的偏移查询；时区不可用时抛 RangeError（Intl 的校验）。 */
  static of(timeZone: string): ZoneOffsets {
    let zone = ZoneOffsets.cache.get(timeZone);
    if (!zone) {
      zone = new ZoneOffsets(timeZone);
      ZoneOffsets.cache.set(timeZone, zone);
    }
    return zone;
  }

  /**
   * 时刻 millis 的总偏移（毫秒）。超出 Intl 能换算的范围时按 tzdata 的可观察行为换算：早于 1600 年取 1600 年的偏移
   * （tzdata 最早的切换在其后，之前都是 LMT 或首个标准偏移）；晚于 2500 年按 400 年的公历周期平移到 2100–2500 年
   * （其后只有按年循环的规则，与 Java ZoneInfo 的 lastRule、Go 的 TZ 扩展串相同）。Cron 的大步长回绕会把字段设到
   * 公元前后数十万年（年份边界样本），这里不依赖 JS Date 的范围。
   */
  offsetAt(millis: number): number {
    let at = millis;
    if (at < MIN_INTL_MILLIS) {
      at = MIN_INTL_MILLIS;
    } else if (at >= MAX_INTL_MILLIS) {
      at -= Math.ceil((at - MAX_INTL_MILLIS + 1) / CYCLE_MILLIS) * CYCLE_MILLIS;
    }
    const table = this.yearOffsets(utcYearOf(at));
    let low = 0;
    let high = table.starts.length - 1;
    while (low < high) {
      const mid = (low + high + 1) >>> 1;
      if ((table.starts[mid] as number) <= millis) {
        low = mid;
      } else {
        high = mid - 1;
      }
    }
    return table.offsets[low] as number;
  }

  /**
   * 墙上时间 wall（按 UTC 解释的毫秒）对应的总偏移：最后一个满足「切换时刻 + 切换后偏移 <= wall」的时段的偏移
   * （Java ZoneInfo#getTransitionIndex 的 WALL_TIME）。从 wall 之前两天的时段起向后找，任何时区的偏移都不超过一天，
   * 起点所在的时段一定满足条件。
   */
  wallOffset(wall: number): number {
    if (wall < MIN_INTL_MILLIS) {
      return this.offsetAt(MIN_INTL_MILLIS);
    }
    if (wall >= MAX_INTL_MILLIS) {
      return this.wallOffset(wall - Math.ceil((wall - MAX_INTL_MILLIS + 1) / CYCLE_MILLIS) * CYCLE_MILLIS);
    }
    const from = wall - 2 * DAY_MILLIS;
    let offset = this.offsetAt(from);
    for (const [at, next] of this.transitionsAfter(from, wall + 2 * DAY_MILLIS)) {
      if (at + next > wall) {
        break;
      }
      offset = next;
    }
    return offset;
  }

  /** (from, to] 内的切换（时刻、切换后偏移），按时间升序。 */
  private transitionsAfter(from: number, to: number): [number, number][] {
    const out: [number, number][] = [];
    const last = utcYearOf(to);
    for (let year = utcYearOf(from); year <= last; year++) {
      const table = this.yearOffsets(year);
      for (let i = 1; i < table.starts.length; i++) {
        const at = table.starts[i] as number;
        if (at > from && at <= to) {
          out.push([at, table.offsets[i] as number]);
        }
      }
      // 年初的切换（与上一年末的偏移不同）
      const start = table.starts[0] as number;
      if (start > from && start <= to && year > 1) {
        const previous = this.yearOffsets(year - 1);
        if (previous.offsets.at(-1) !== table.offsets[0]) {
          out.push([start, table.offsets[0] as number]);
        }
      }
    }
    return out.sort((a, b) => a[0] - b[0]);
  }

  private yearOffsets(year: number): YearOffsets {
    let table = this.years.get(year);
    if (table) {
      return table;
    }
    const begin = Date.UTC(year, 0, 1);
    const end = Date.UTC(year + 1, 0, 1);
    const starts = [begin];
    const offsets = [this.sample(begin)];
    let previousAt = begin;
    let previous = offsets[0] as number;
    for (let at = begin + DAY_MILLIS; ; at += DAY_MILLIS) {
      const point = Math.min(at, end - 1000);
      const offset = this.sample(point);
      if (offset !== previous) {
        this.findTransitions(previousAt, previous, point, offset, starts, offsets);
      }
      previousAt = point;
      previous = offset;
      if (point >= end - 1000) {
        break;
      }
    }
    table = { starts, offsets };
    this.years.set(year, table);
    return table;
  }

  /** low 处偏移 lowOffset、high 处偏移 highOffset（不同，两者都是整秒）：按秒二分找出其间的切换。 */
  private findTransitions(
    low: number,
    lowOffset: number,
    high: number,
    highOffset: number,
    starts: number[],
    offsets: number[],
  ): void {
    if (high - low <= 1000) {
      starts.push(high);
      offsets.push(highOffset);
      return;
    }
    const mid = low + Math.floor((high - low) / 2000) * 1000;
    const midOffset = this.sample(mid);
    if (midOffset !== lowOffset) {
      this.findTransitions(low, lowOffset, mid, midOffset, starts, offsets);
    }
    if (midOffset !== highOffset) {
      this.findTransitions(mid, midOffset, high, highOffset, starts, offsets);
    }
  }

  /** Intl 换算的偏移（秒精度）。 */
  private sample(millis: number): number {
    const match = LOCAL_TEXT.exec(this.formatter.format(new Date(millis)));
    if (!match) {
      throw new Error(`无法解析时区 ${this.timeZone} 的本地时间`);
    }
    const [, month, day, year, hour, minute, second] = match.map(Number) as number[];
    const local = new Date(0);
    local.setUTCFullYear(year as number, (month as number) - 1, day as number);
    local.setUTCHours(hour as number, minute as number, second as number, 0);
    return local.getTime() - Math.floor(millis / 1000) * 1000;
  }
}

/** java.util.GregorianCalendar 宽松模式中 Quartz 用到的部分。 */
export class GregorianCalendar {
  /** 年、月（0 起）、日、时、分、秒、毫秒。 */
  private readonly fields = [0, 0, 0, 0, 0, 0, 0];
  /** 超出安全整数范围时为 bigint（Java long 的取值，见 computeTime）。 */
  private millis: number | bigint = 0;
  private dayOfWeek = 1;
  private dirty = false;

  constructor(
    private readonly zone: ZoneOffsets,
    millis: number,
  ) {
    this.setTimeInMillis(millis);
  }

  setTimeInMillis(millis: number | bigint): void {
    this.millis = millis;
    let days: number;
    let timeOfDay: number;
    if (typeof millis === 'bigint') {
      const local = millis + BigInt(this.zone.offsetAt(Number(millis)));
      let bigDays = local / DAY_MILLIS_BIG;
      if (local % DAY_MILLIS_BIG < 0n) {
        bigDays -= 1n;
      }
      days = Number(bigDays);
      timeOfDay = Number(local - bigDays * DAY_MILLIS_BIG);
    } else {
      const local = millis + this.zone.offsetAt(millis);
      days = floorDiv(local, DAY_MILLIS);
      timeOfDay = local - days * DAY_MILLIS;
    }
    const [year, month, day] = civilFromDays(days);
    this.fields[CAL_YEAR] = year;
    this.fields[CAL_MONTH] = month - 1;
    this.fields[CAL_DAY_OF_MONTH] = day;
    this.fields[CAL_MILLISECOND] = timeOfDay % 1000;
    timeOfDay = Math.trunc(timeOfDay / 1000);
    this.fields[CAL_SECOND] = timeOfDay % 60;
    timeOfDay = Math.trunc(timeOfDay / 60);
    this.fields[CAL_MINUTE] = timeOfDay % 60;
    this.fields[CAL_HOUR_OF_DAY] = Math.trunc(timeOfDay / 60);
    this.dayOfWeek = floorMod(days + 4, 7) + 1; // 1970-01-01 是星期四；Calendar.SUNDAY = 1
    this.dirty = false;
  }

  set(field: number, value: number): void {
    this.fields[field] = value;
    this.dirty = true;
  }

  get(field: number): number {
    if (this.dirty) {
      this.setTimeInMillis(this.computeTime());
    }
    return field === CAL_DAY_OF_WEEK ? this.dayOfWeek : (this.fields[field] as number);
  }

  /** 毫秒时刻；超出安全整数范围时是近似值（只用于比较，这类时刻的年份远超 2999 或远早于 1970）。 */
  timeInMillis(): number {
    const millis = this.dirty ? this.computeTime() : this.millis;
    return Number(millis);
  }

  /**
   * GregorianCalendar#computeTime 的宽松换算。字段本身都在安全整数内；毫秒数超出时改用 bigint，并与 Java long
   * 一样按 64 位补码回绕（Cron 的大步长回绕把小时设到 ±2^31 时，Quartz 逐轮后退数十万年，直到 long 溢出为正、
   * 年份超过 2999 结束，年份边界样本覆盖）。
   */
  private computeTime(): number | bigint {
    let year = this.fields[CAL_YEAR] as number;
    let month = this.fields[CAL_MONTH] as number;
    year += floorDiv(month, 12);
    month = floorMod(month, 12);
    let fixedDate = fixedDateOf(year, month + 1) + (this.fields[CAL_DAY_OF_MONTH] as number) - 1;
    let timeOfDay =
      (((this.fields[CAL_HOUR_OF_DAY] as number) * 60 + (this.fields[CAL_MINUTE] as number)) * 60 +
        (this.fields[CAL_SECOND] as number)) *
        1000 +
      (this.fields[CAL_MILLISECOND] as number);
    fixedDate += Math.trunc(timeOfDay / DAY_MILLIS);
    timeOfDay %= DAY_MILLIS;
    while (timeOfDay < 0) {
      timeOfDay += DAY_MILLIS;
      fixedDate--;
    }
    const wall = (fixedDate - EPOCH_FIXED_DATE) * DAY_MILLIS + timeOfDay;
    if (Math.abs(wall) <= SAFE_MILLIS) {
      return wall - this.zone.wallOffset(wall);
    }
    const bigWall = BigInt.asIntN(64, BigInt(fixedDate - EPOCH_FIXED_DATE) * DAY_MILLIS_BIG + BigInt(timeOfDay));
    const millis = BigInt.asIntN(64, bigWall - BigInt(this.zone.wallOffset(Number(bigWall))));
    return millis >= -SAFE_MILLIS_BIG && millis <= SAFE_MILLIS_BIG ? Number(millis) : millis;
  }
}

/** 1970-01-01 起的天数对应的公历年、月（1 起）、日（Howard Hinnant 的 civil_from_days，不受 JS Date 范围限制）。 */
function civilFromDays(epochDays: number): [number, number, number] {
  const z = epochDays + 719_468;
  const era = floorDiv(z, 146_097);
  const doe = z - era * 146_097;
  const yoe = Math.trunc((doe - Math.trunc(doe / 1460) + Math.trunc(doe / 36_524) - Math.trunc(doe / 146_096)) / 365);
  const doy = doe - (365 * yoe + Math.trunc(yoe / 4) - Math.trunc(yoe / 100));
  const mp = Math.trunc((5 * doy + 2) / 153);
  const day = doy - Math.trunc((153 * mp + 2) / 5) + 1;
  const month = mp < 10 ? mp + 3 : mp - 9;
  return [yoe + era * 400 + (month <= 2 ? 1 : 0), month, day];
}

/** 时刻所在的 UTC 年份。 */
function utcYearOf(millis: number): number {
  return civilFromDays(floorDiv(millis, DAY_MILLIS))[0];
}

/** 公历 year 年 month（1 起）月 1 日的固定日编号。 */
function fixedDateOf(year: number, month: number): number {
  const prev = year - 1;
  let days =
    365 * prev + floorDiv(prev, 4) - floorDiv(prev, 100) + floorDiv(prev, 400) + Math.trunc((367 * month - 362) / 12);
  if (month > 2) {
    days -= isLeap(year) ? 1 : 2;
  }
  return days + 1;
}

function isLeap(year: number): boolean {
  return floorMod(year, 4) === 0 && (floorMod(year, 100) !== 0 || floorMod(year, 400) === 0);
}

function floorDiv(a: number, b: number): number {
  return Math.floor(a / b);
}

function floorMod(a: number, b: number): number {
  return a - floorDiv(a, b) * b;
}
