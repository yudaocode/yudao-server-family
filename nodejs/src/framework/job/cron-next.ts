// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：
//
//   All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
//   Copyright IBM Corp. 2024, 2025
//
// Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
// with the License. A copy of the License is in the LICENSE file of this directory, or at
// http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
// either express or implied. See the License for the specific language governing permissions and limitations
// under the License.
//
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 TypeScript（getTimeAfter 及其辅助方法），Calendar
// 换成 calendar.ts 的宽松换算，运行时异常改为 CronComputeError；改动明细与归属见同目录 NOTICE。

import {
  CAL_DAY_OF_MONTH,
  CAL_DAY_OF_WEEK,
  CAL_HOUR_OF_DAY,
  CAL_MILLISECOND,
  CAL_MINUTE,
  CAL_MONTH,
  CAL_SECOND,
  CAL_YEAR,
  GregorianCalendar,
  type ZoneOffsets,
} from './calendar.js';
import {
  type Cron,
  type IntSet,
  JavaException,
  LAST_DAY_OFFSET_END,
  LAST_DAY_OFFSET_START,
  NO_SPEC_INT,
  throwJava,
} from './cron.js';

/** 计算下一次触发时 Quartz 抛出的运行时异常（如某个字段的取值集合为空）。 */
export class CronComputeError extends Error {
  constructor(expression: string, javaName: string) {
    super(`计算 CRON 表达式 "${expression}" 的下一次触发时间失败：${javaName}`);
    this.name = 'CronComputeError';
  }
}

/** 计算「W」时 Quartz 用 Calendar.getInstance() 取当前时刻，未清零的毫秒参与比较。 */
let nowMillis = (): number => Date.now();

/** 只供测试替换「W」计算用的当前时刻。 */
export function setNowForTest(now: (() => number) | undefined): void {
  nowMillis = now ?? ((): number => Date.now());
}

/**
 * CronExpression#getNextValidTimeAfter：afterMillis 之后（不含）的下一次触发时刻（毫秒），按 zone 的墙上时间计算。
 * 没有更多触发时间时返回 null；Quartz 计算时抛出的运行时异常以 CronComputeError 抛出。
 */
export function nextAfter(cron: Cron, afterMillis: number, zone: ZoneOffsets): number | null {
  try {
    return timeAfter(cron, afterMillis, zone);
  } catch (error) {
    if (error instanceof JavaException) {
      throw new CronComputeError(cron.expression, error.javaName);
    }
    throw error;
  }
}

/** from 之后、不晚于 now 的最后一个触发时刻，没有时返回 from。二分查找，不逐个走过积压。 */
export function latestUntil(cron: Cron, from: number, now: number, zone: ZoneOffsets): number {
  let latest = from;
  let end = now; // (end, now] 内没有触发
  while (end - latest >= 1000) {
    const middle = Math.floor((latest + end) / 2);
    const next = nextAfter(cron, middle, zone);
    if (next !== null && next <= now) {
      latest = next;
    } else {
      end = middle;
    }
  }
  return latest;
}

/** CronUtils#getNextTimes：从 nowMillis 起连续 n 个触发时刻，没有更多时提前结束。 */
export function nextTimes(cron: Cron, now: number, n: number, zone: ZoneOffsets): number[] {
  const times: number[] = [];
  let at = now;
  for (let k = 0; k < n; k++) {
    const next = nextAfter(cron, at, zone);
    if (next === null) {
      break;
    }
    times.push(next);
    at = next;
  }
  return times;
}

/** CronExpression#getTimeAfter 的逐行移植。 */
function timeAfter(cron: Cron, afterIn: number, zone: ZoneOffsets): number | null {
  const cl = new GregorianCalendar(zone, 0);
  // 向后移一秒，计算的是「之后」的时刻；不处理毫秒
  const afterMillis = afterIn + 1000;
  cl.setTimeInMillis(afterMillis);
  cl.set(CAL_MILLISECOND, 0);

  for (;;) {
    if (cl.get(CAL_YEAR) > 2999) {
      return null; // 防止死循环
    }

    let sec = cl.get(CAL_SECOND);
    let minute = cl.get(CAL_MINUTE);

    // 秒
    const nextSec = cron.seconds.ceiling(sec);
    if (nextSec !== undefined) {
      sec = nextSec;
    } else {
      sec = cron.seconds.first();
      minute++;
      cl.set(CAL_MINUTE, minute);
    }
    cl.set(CAL_SECOND, sec);

    minute = cl.get(CAL_MINUTE);
    let hr = cl.get(CAL_HOUR_OF_DAY);
    let t = -1;

    // 分
    const nextMinute = cron.minutes.ceiling(minute);
    if (nextMinute !== undefined) {
      t = minute;
      minute = nextMinute;
    } else {
      minute = cron.minutes.first();
      hr++;
    }
    if (minute !== t) {
      cl.set(CAL_SECOND, 0);
      cl.set(CAL_MINUTE, minute);
      setCalendarHour(cl, hr);
      continue;
    }
    cl.set(CAL_MINUTE, minute);

    hr = cl.get(CAL_HOUR_OF_DAY);
    let day = cl.get(CAL_DAY_OF_MONTH);
    t = -1;

    // 时
    const nextHour = cron.hours.ceiling(hr);
    if (nextHour !== undefined) {
      t = hr;
      hr = nextHour;
    } else {
      hr = cron.hours.first();
      day++;
    }
    if (hr !== t) {
      cl.set(CAL_SECOND, 0);
      cl.set(CAL_MINUTE, 0);
      cl.set(CAL_DAY_OF_MONTH, day);
      setCalendarHour(cl, hr);
      continue;
    }
    cl.set(CAL_HOUR_OF_DAY, hr);

    day = cl.get(CAL_DAY_OF_MONTH);
    let mon = cl.get(CAL_MONTH) + 1;
    // Quartz 此处的 t = -1 之后不再读取，省略
    const tmon = mon;

    // 日
    const dayOfMSpec = !cron.daysOfMonth.contains(NO_SPEC_INT);
    const dayOfWSpec = !cron.daysOfWeek.contains(NO_SPEC_INT);
    if (dayOfMSpec && !dayOfWSpec) {
      // 按每月第几天
      const year = cl.get(CAL_YEAR);
      const smallestDay = findSmallestDay(day, mon, year, cron.daysOfMonth);
      const weekdayDay = findSmallestDay(day, mon, year, cron.nearestWeekdays);
      t = day;
      day = -1;
      if (weekdayDay !== undefined) {
        day = weekdayDay;
        const tcal = new GregorianCalendar(zone, nowMillis());
        tcal.set(CAL_SECOND, 0);
        tcal.set(CAL_MINUTE, 0);
        tcal.set(CAL_HOUR_OF_DAY, 0);
        tcal.set(CAL_DAY_OF_MONTH, day);
        tcal.set(CAL_MONTH, mon - 1);
        tcal.set(CAL_YEAR, cl.get(CAL_YEAR));

        const ldom = lastDayOfMonth(mon, cl.get(CAL_YEAR));
        const dow = tcal.get(CAL_DAY_OF_WEEK);
        if (dow === 7 && day === 1) {
          day += 2; // 周六且是 1 号
        } else if (dow === 7) {
          day--;
        } else if (dow === 1 && day === ldom) {
          day -= 2; // 周日且是月末
        } else if (dow === 1) {
          day++;
        }

        tcal.set(CAL_SECOND, sec);
        tcal.set(CAL_MINUTE, minute);
        tcal.set(CAL_HOUR_OF_DAY, hr);
        tcal.set(CAL_DAY_OF_MONTH, day);
        tcal.set(CAL_MONTH, mon - 1);
        if (tcal.timeInMillis() < afterMillis) {
          day = -1;
        }
      }

      let needAdvance = false;
      if (smallestDay !== undefined) {
        if (day === -1 || smallestDay < day) {
          day = smallestDay;
          needAdvance = true;
        }
      } else if (day === -1) {
        day = 1;
        mon++;
        needAdvance = true;
      }
      if (needAdvance && (day !== t || mon !== tmon)) {
        cl.set(CAL_SECOND, 0);
        cl.set(CAL_MINUTE, 0);
        cl.set(CAL_HOUR_OF_DAY, 0);
        cl.set(CAL_DAY_OF_MONTH, day);
        cl.set(CAL_MONTH, mon - 1);
        continue;
      }
    } else if (dayOfWSpec && !dayOfMSpec) {
      // 按星期
      if (cron.lastDayOfWeek) {
        // 本月最后一个星期几
        const dow = cron.daysOfWeek.first();
        const cDow = cl.get(CAL_DAY_OF_WEEK);
        let daysToAdd = 0;
        if (cDow < dow) {
          daysToAdd = dow - cDow;
        }
        if (cDow > dow) {
          daysToAdd = dow + (7 - cDow);
        }
        const lDay = lastDayOfMonth(mon, cl.get(CAL_YEAR));
        if (day + daysToAdd > lDay) {
          // 本月的已经错过
          resetToMonth(cl, 1, mon);
          continue;
        }
        while (day + daysToAdd + 7 <= lDay) {
          daysToAdd += 7;
        }
        day += daysToAdd;
        if (daysToAdd > 0) {
          resetToMonth(cl, day, mon - 1);
          continue;
        }
      } else if (cron.nthDayOfWeek !== 0) {
        // 本月第 N 个星期几
        const dow = cron.daysOfWeek.first();
        const cDow = cl.get(CAL_DAY_OF_WEEK);
        let daysToAdd = 0;
        if (cDow < dow) {
          daysToAdd = dow - cDow;
        } else if (cDow > dow) {
          daysToAdd = dow + (7 - cDow);
        }
        const dayShifted = daysToAdd > 0;
        day += daysToAdd;
        let weekOfMonth = Math.trunc(day / 7);
        if (day % 7 > 0) {
          weekOfMonth++;
        }
        daysToAdd = (cron.nthDayOfWeek - weekOfMonth) * 7;
        day += daysToAdd;
        if (daysToAdd < 0 || day > lastDayOfMonth(mon, cl.get(CAL_YEAR))) {
          resetToMonth(cl, 1, mon);
          continue;
        } else if (daysToAdd > 0 || dayShifted) {
          resetToMonth(cl, day, mon - 1);
          continue;
        }
      } else {
        const cDow = cl.get(CAL_DAY_OF_WEEK);
        const dow = cron.daysOfWeek.ceiling(cDow) ?? cron.daysOfWeek.first();
        let daysToAdd = 0;
        if (cDow < dow) {
          daysToAdd = dow - cDow;
        }
        if (cDow > dow) {
          daysToAdd = dow + (7 - cDow);
        }
        const lDay = lastDayOfMonth(mon, cl.get(CAL_YEAR));
        if (day + daysToAdd > lDay) {
          // 会越过月末
          resetToMonth(cl, 1, mon);
          continue;
        } else if (daysToAdd > 0) {
          resetToMonth(cl, day + daysToAdd, mon - 1);
          continue;
        }
      }
    } else {
      throwJava('UnsupportedOperationException');
    }
    cl.set(CAL_DAY_OF_MONTH, day);

    mon = cl.get(CAL_MONTH) + 1;
    let year = cl.get(CAL_YEAR);
    t = -1;

    // 表达式永远不会触发时，到这里结束
    if (year > cron.maxYear) {
      return null;
    }

    // 月
    const nextMonth = cron.months.ceiling(mon);
    if (nextMonth !== undefined) {
      t = mon;
      mon = nextMonth;
    } else {
      mon = cron.months.first();
      year++;
    }
    if (mon !== t) {
      cl.set(CAL_SECOND, 0);
      cl.set(CAL_MINUTE, 0);
      cl.set(CAL_HOUR_OF_DAY, 0);
      cl.set(CAL_DAY_OF_MONTH, 1);
      cl.set(CAL_MONTH, mon - 1);
      cl.set(CAL_YEAR, year);
      continue;
    }
    cl.set(CAL_MONTH, mon - 1);

    year = cl.get(CAL_YEAR);

    // 年
    const nextYear = cron.years.ceiling(year);
    if (nextYear === undefined) {
      return null; // 没有更多年份
    }
    t = year;
    year = nextYear;
    if (year !== t) {
      cl.set(CAL_SECOND, 0);
      cl.set(CAL_MINUTE, 0);
      cl.set(CAL_HOUR_OF_DAY, 0);
      cl.set(CAL_DAY_OF_MONTH, 1);
      cl.set(CAL_MONTH, 0);
      cl.set(CAL_YEAR, year);
      continue;
    }
    cl.set(CAL_YEAR, year);
    return cl.timeInMillis();
  }
}

/** 时分秒清零，设为 month0（0 起，可溢出进位）月的 day 日。 */
function resetToMonth(cl: GregorianCalendar, day: number, month0: number): void {
  cl.set(CAL_SECOND, 0);
  cl.set(CAL_MINUTE, 0);
  cl.set(CAL_HOUR_OF_DAY, 0);
  cl.set(CAL_DAY_OF_MONTH, day);
  cl.set(CAL_MONTH, month0);
}

/** 设置小时；夏令时跳过该小时时改设下一小时。 */
function setCalendarHour(cl: GregorianCalendar, hour: number): void {
  cl.set(CAL_HOUR_OF_DAY, hour);
  if (cl.get(CAL_HOUR_OF_DAY) !== hour && hour !== 24) {
    cl.set(CAL_HOUR_OF_DAY, hour + 1);
  }
}

function lastDayOfMonth(month: number, year: number): number {
  switch (month) {
    case 1:
    case 3:
    case 5:
    case 7:
    case 8:
    case 10:
    case 12:
      return 31;
    case 2:
      return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0 ? 29 : 28;
    case 4:
    case 6:
    case 9:
    case 11:
      return 30;
    default:
      return throwJava('IllegalArgumentException'); // Illegal month number
  }
}

/**
 * 本月 day 及之后最近的一天：「L」「L-n」存为 LAST_DAY_OFFSET_END 减偏移，与普通日期比较时用 Quartz 原样的换算
 * （含它的比较方式）。没有时返回 undefined。
 */
function findSmallestDay(day: number, mon: number, year: number, set: IntSet): number | undefined {
  if (set.isEmpty()) {
    return undefined;
  }
  const lastDay = lastDayOfMonth(mon, year);
  let smallestDay = 2147483647;
  const offset = set.ceiling(LAST_DAY_OFFSET_END - (lastDay - day));
  if (offset !== undefined) {
    smallestDay = offset - LAST_DAY_OFFSET_START + 1;
  }
  const first = set.ceiling(day);
  if (first !== undefined && first < LAST_DAY_OFFSET_START && first < smallestDay && first <= lastDay) {
    return first;
  }
  if (smallestDay === 2147483647) {
    return undefined;
  }
  return smallestDay + lastDay - LAST_DAY_OFFSET_START + 1;
}
