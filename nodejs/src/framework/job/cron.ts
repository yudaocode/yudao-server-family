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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 TypeScript（解析、校验部分），并为年份字段的展开
// 加了上限；改动明细与归属见同目录 NOTICE。

/**
 * Quartz Cron 表达式（解析与校验）。移植自 Quartz 2.5.2 的 org.quartz.CronExpression，逐行对照 Go 的同名移植
 * （go/internal/framework/job/cron.go），校验与下一次触发时间与 Java 逐条一致（testdata 的差分样本），包括它的已知
 * 怪癖：月份与星期名称之后的步长被忽略、跨界范围、「L」「W」「#」的组合、99 与 98 被当作「*」与「?」的标记、
 * 夏令时切换时按 Java Calendar 的宽松换算。
 *
 * Java 的 String 按 UTF-16 下标取值，JavaScript 字符串同为 UTF-16 码元，下标直接对应；越界时同 Java 抛异常。
 */

import { javaDigitOf, javaUpperOf } from './java-chars.js';

export const FIELD_SECOND = 0;
export const FIELD_MINUTE = 1;
export const FIELD_HOUR = 2;
export const FIELD_DAY_OF_MONTH = 3;
export const FIELD_MONTH = 4;
export const FIELD_DAY_OF_WEEK = 5;
export const FIELD_YEAR = 6;

/** '*' */
export const ALL_SPEC_INT = 99;
/** '?' */
export const NO_SPEC_INT = 98;
const MAX_LAST_DAY_OFFSET = 30;
/** "L-30" */
export const LAST_DAY_OFFSET_START = 32;
/** "L" */
export const LAST_DAY_OFFSET_END = LAST_DAY_OFFSET_START + MAX_LAST_DAY_OFFSET;

const MONTH_MAP = new Map([
  ['JAN', 0],
  ['FEB', 1],
  ['MAR', 2],
  ['APR', 3],
  ['MAY', 4],
  ['JUN', 5],
  ['JUL', 6],
  ['AUG', 7],
  ['SEP', 8],
  ['OCT', 9],
  ['NOV', 10],
  ['DEC', 11],
]);
const DAY_MAP = new Map([
  ['SUN', 1],
  ['MON', 2],
  ['TUE', 3],
  ['WED', 4],
  ['THU', 5],
  ['FRI', 6],
  ['SAT', 7],
]);

/** CronExpression.MAX_YEAR：类加载时的当前年份加 100，默认的年份字段到此为止。 */
export const DEFAULT_MAX_YEAR = new Date().getFullYear() + 100;

/**
 * 解析的表达式长度上限（UTF-8 字节）。Quartz 不限长度；infra_job.cron_expression 是 varchar(32)，远超它的表达式
 * Java 能解析时同样在写库时失败（系统异常）。这里先于分词拒绝，分词与逐段校验的工作量随之有界。
 */
export const MAX_EXPRESSION_LENGTH = 64 << 10;

/**
 * 整个表达式解析时展开的迭代上限（按 Java 循环的迭代次数，单个取值计 1 次），各字段、各段累计；「L」「W」「#」等
 * 不经 addToSet 的日历取值同样每个计 1 次。单段合法字段不超过几百次，年份段不超过约一千次；超过上限的年份表达式
 * Java 需要同样多次 TreeSet 插入（1970-2147483647 等耗尽 256 MB 堆，回绕的不终止），逗号连接的大量小段在 Java
 * 同样逐个插入、耗时随长度增长。这里一律按「表达式不正确」拒绝（同 Go）。
 */
export const MAX_EXPAND_STEPS = 1 << 20;

/**
 * getTimeAfter 每轮先判断年份大于 2999 即返回 null，大于它的取值只经 tailSet(year).first() 取出后设进 Calendar、
 * 下一轮即返回 null：取哪一个结果都相同，所以统一记为哨兵 YEAR_BEYOND，不保存原值。年份字段的查询值总是正数，
 * 不大于 0 的取值永远用不到。
 */
const MAX_RELEVANT_YEAR = 2999;
export const YEAR_BEYOND = MAX_RELEVANT_YEAR + 1;

/** 表达式不能解析（Quartz ParseException 及解析时的运行时异常）。 */
export class InvalidCronError extends Error {
  constructor(readonly detail: string) {
    super('CRON 表达式不正确');
    this.name = 'InvalidCronError';
  }
}

/** Quartz 的 ParseException。 */
class ParseError extends Error {}

/** Java 运行时异常（越界、NumberFormatException 等），在解析与计算的入口被转换。 */
export class JavaException extends Error {
  constructor(readonly javaName: string) {
    super(javaName);
    this.name = 'JavaException';
  }
}

function throwParse(message: string): never {
  throw new ParseError(message);
}

export function throwJava(name: string): never {
  throw new JavaException(name);
}

/** Java TreeSet<Integer> 用到的操作（有序数组）。 */
export class IntSet {
  readonly values: number[] = [];

  add(value: number): void {
    const index = this.lowerBound(value);
    if (this.values[index] !== value) {
      this.values.splice(index, 0, value);
    }
  }

  contains(value: number): boolean {
    return this.values[this.lowerBound(value)] === value;
  }

  isEmpty(): boolean {
    return this.values.length === 0;
  }

  first(): number {
    if (this.values.length === 0) {
      throwJava('NoSuchElementException');
    }
    return this.values[0] as number;
  }

  last(): number {
    if (this.values.length === 0) {
      throwJava('NoSuchElementException');
    }
    return this.values[this.values.length - 1] as number;
  }

  /** 不小于 value 的最小值（tailSet(value).first()），没有时为 undefined。 */
  ceiling(value: number): number | undefined {
    return this.values[this.lowerBound(value)];
  }

  private lowerBound(value: number): number {
    let low = 0;
    let high = this.values.length;
    while (low < high) {
      const mid = (low + high) >>> 1;
      if ((this.values[mid] as number) < value) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    return low;
  }
}

/** 解析后的 Quartz Cron 表达式。字段集合只供同目录的计算（cron-next.ts）读取。 */
export class Cron {
  readonly seconds = new IntSet();
  readonly minutes = new IntSet();
  readonly hours = new IntSet();
  readonly daysOfMonth = new IntSet();
  readonly nearestWeekdays = new IntSet();
  readonly months = new IntSet();
  readonly daysOfWeek = new IntSet();
  readonly years = new IntSet();
  lastDayOfWeek = false;
  nthDayOfWeek = 0;
  /** 解析时已展开的迭代次数（全表达式累计，见 MAX_EXPAND_STEPS）。 */
  expandSteps = 0;

  /** @internal 用 parseCron 构造。 */
  constructor(
    readonly expression: string,
    readonly maxYear: number,
  ) {}

  toString(): string {
    return this.expression;
  }

  set(field: number): IntSet {
    switch (field) {
      case FIELD_SECOND:
        return this.seconds;
      case FIELD_MINUTE:
        return this.minutes;
      case FIELD_HOUR:
        return this.hours;
      case FIELD_DAY_OF_MONTH:
        return this.daysOfMonth;
      case FIELD_MONTH:
        return this.months;
      case FIELD_DAY_OF_WEEK:
        return this.daysOfWeek;
      default:
        return this.years;
    }
  }

  buildExpression(expression: string): void {
    let exprOn = FIELD_SECOND;
    const tokens = javaTokens(expression, ' \t');
    if (tokens.length > 7) {
      throwParse('Invalid expression has too many terms');
    }
    for (const token of tokens) {
      if (exprOn > FIELD_YEAR) {
        break;
      }
      const expr = javaTrimLow(token);
      if (exprOn === FIELD_DAY_OF_WEEK && expr.includes('L') && expr.length > 1 && expr.includes(',')) {
        throwParse("Support for specifying 'L' with other days of the week is not implemented");
      }
      if (exprOn === FIELD_DAY_OF_WEEK && expr.includes('#') && expr.indexOf('#', expr.indexOf('#') + 1) !== -1) {
        throwParse('Support for specifying multiple "nth" days is not implemented.');
      }
      for (const value of javaTokens(expr, ',')) {
        this.storeExpressionVals(0, value, exprOn);
      }
      exprOn++;
    }
    if (exprOn <= FIELD_DAY_OF_WEEK) {
      throwParse('Unexpected end of expression.');
    }
    if (exprOn <= FIELD_YEAR) {
      this.storeExpressionVals(0, '*', FIELD_YEAR);
    }
    const dayOfMSpec = !this.daysOfMonth.contains(NO_SPEC_INT);
    const dayOfWSpec = !this.daysOfWeek.contains(NO_SPEC_INT);
    if ((!dayOfMSpec || dayOfWSpec) && (!dayOfWSpec || dayOfMSpec)) {
      throwParse('Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.');
    }
  }

  private storeExpressionVals(pos: number, s: string, type: number): number {
    let incr = 0;
    let i = skipWhiteSpace(pos, s);
    if (i >= s.length) {
      return i;
    }
    let ch = charAt(s, i);
    if (ch >= 0x41 && ch <= 0x5a && s !== 'L' && s !== 'LW' && !isLastDayToken(s)) {
      let sub = substring(s, i, i + 3);
      let sval = -1;
      let eval_ = -1;
      if (type === FIELD_MONTH) {
        sval = (MONTH_MAP.get(sub) ?? -1) + 1;
        if (sval <= 0) {
          throwParse(`Invalid Month value: '${sub}'`);
        }
        if (s.length > i + 3) {
          ch = charAt(s, i + 3);
          if (ch === 0x2d) {
            i += 4;
            sub = substring(s, i, i + 3);
            eval_ = (MONTH_MAP.get(sub) ?? -1) + 1;
            if (eval_ <= 0) {
              throwParse(`Invalid Month value: '${sub}'`);
            }
          }
        }
      } else if (type === FIELD_DAY_OF_WEEK) {
        sval = DAY_MAP.get(sub) ?? -1;
        if (sval < 0) {
          throwParse(`Invalid Day-of-Week value: '${sub}'`);
        }
        if (s.length > i + 3) {
          ch = charAt(s, i + 3);
          if (ch === 0x2d) {
            i += 4;
            sub = substring(s, i, i + 3);
            eval_ = DAY_MAP.get(sub) ?? -1;
            if (eval_ < 0) {
              throwParse(`Invalid Day-of-Week value: '${sub}'`);
            }
          } else if (ch === 0x23) {
            i += 4;
            this.nthDayOfWeek = parseNth(s, i);
          } else if (ch === 0x4c) {
            this.lastDayOfWeek = true;
            i++;
          }
        }
      } else {
        throwParse(`Illegal characters for this position: '${sub}'`);
      }
      if (eval_ !== -1) {
        incr = 1;
      }
      this.addToSet(sval, eval_, incr, type);
      return i + 3;
    }

    if (ch === 0x3f) {
      // '?'
      i++;
      if (i + 1 < s.length && charAt(s, i) !== 0x20 && charAt(s, i + 1) !== 0x09) {
        throwParse("Illegal character after '?'");
      }
      if (type !== FIELD_DAY_OF_WEEK && type !== FIELD_DAY_OF_MONTH) {
        throwParse("'?' can only be specified for Day-of-Month or Day-of-Week.");
      }
      if (type === FIELD_DAY_OF_WEEK && !this.daysOfMonth.isEmpty() && this.daysOfMonth.last() === NO_SPEC_INT) {
        throwParse("'?' can only be specified for Day-of-Month -OR- Day-of-Week.");
      }
      this.addToSet(NO_SPEC_INT, -1, 0, type);
      return i;
    }

    if (ch === 0x2a || ch === 0x2f) {
      // '*' '/'
      if (ch === 0x2a && i + 1 >= s.length) {
        this.addToSet(ALL_SPEC_INT, -1, incr, type);
        return i + 1;
      } else if (ch === 0x2f && (i + 1 >= s.length || charAt(s, i + 1) === 0x20 || charAt(s, i + 1) === 0x09)) {
        throwParse("'/' must be followed by an integer.");
      } else if (ch === 0x2a) {
        i++;
      }
      ch = charAt(s, i);
      if (ch === 0x2f) {
        i++;
        if (i >= s.length) {
          throwParse('Unexpected end of string.');
        }
        incr = javaParseInt(substring(s, i, s.length)); // getNumericValue：findNextWhiteSpace 条件恒真，取到结尾
        i++;
        if (incr > 10) {
          i++;
        }
        checkIncrementRange(incr, type);
      } else {
        incr = 1;
      }
      this.addToSet(ALL_SPEC_INT, -1, incr, type);
      return i;
    } else if (ch === 0x4c) {
      // 'L'
      if (type < FIELD_DAY_OF_MONTH) {
        throwParse("'L' not expected in seconds, minutes or hours fields.");
      }
      i++;
      if (type === FIELD_DAY_OF_WEEK) {
        this.addToSet(7, 7, 0, type);
      }
      if (type === FIELD_DAY_OF_MONTH) {
        let dom = LAST_DAY_OFFSET_END;
        let nearestWeekday = false;
        if (s.length > i) {
          ch = charAt(s, i);
          if (ch === 0x2d) {
            const [value, next] = getValue(0, s, i + 1);
            if (value > MAX_LAST_DAY_OFFSET) {
              throwParse(`Offset from last day must be <= ${MAX_LAST_DAY_OFFSET}`);
            }
            dom -= value;
            i = next;
          }
          if (s.length > i) {
            ch = charAt(s, i);
            if (ch === 0x57) {
              nearestWeekday = true;
              i++;
            }
          }
        }
        this.expand(1);
        if (nearestWeekday) {
          this.nearestWeekdays.add(dom);
        } else {
          this.daysOfMonth.add(dom);
        }
      }
      return i;
    } else if (ch >= 0x30 && ch <= 0x39) {
      let value = javaParseInt(String.fromCharCode(ch));
      i++;
      if (i >= s.length) {
        this.addToSet(value, -1, -1, type);
      } else {
        ch = charAt(s, i);
        if (ch >= 0x30 && ch <= 0x39) {
          [value, i] = getValue(value, s, i);
        }
        return this.checkNext(i, s, value, type);
      }
    } else {
      throwParse('Unexpected character');
    }
    return i;
  }

  private checkNext(pos: number, s: string, value: number, type: number): number {
    let end = -1;
    let i = pos;
    if (i >= s.length) {
      this.addToSet(value, end, -1, type);
      return i;
    }
    let ch = charAt(s, pos);
    switch (ch) {
      case 0x4c: // 'L'
        if (type !== FIELD_DAY_OF_WEEK) {
          throwParse("'L' option is not valid here.");
        }
        if (value < 1 || value > 7) {
          throwParse('Day-of-Week values must be between 1 and 7');
        }
        this.lastDayOfWeek = true;
        this.expand(1);
        this.set(type).add(value);
        return i + 1;
      case 0x57: // 'W'
        if (type !== FIELD_DAY_OF_MONTH) {
          throwParse("'W' option is not valid here.");
        }
        if (value > 31) {
          throwParse("The 'W' option does not make sense with values larger than 31 (max number of days in a month)");
        }
        this.expand(1);
        this.nearestWeekdays.add(value);
        return i + 1;
      case 0x23: // '#'
        if (type !== FIELD_DAY_OF_WEEK) {
          throwParse("'#' option is not valid here.");
        }
        i++;
        this.nthDayOfWeek = parseNth(s, i);
        this.expand(1);
        this.set(type).add(value);
        return i + 1;
      case 0x2d: {
        // '-'
        i++;
        ch = charAt(s, i);
        const v = javaParseInt(String.fromCharCode(ch));
        end = v;
        i++;
        if (i >= s.length) {
          this.addToSet(value, end, 1, type);
          return i;
        }
        ch = charAt(s, i);
        if (ch >= 0x30 && ch <= 0x39) {
          [end, i] = getValue(v, s, i);
        }
        if (i < s.length && charAt(s, i) === 0x2f) {
          i++;
          ch = charAt(s, i);
          const v2 = javaParseInt(String.fromCharCode(ch));
          i++;
          if (i >= s.length) {
            this.addToSet(value, end, v2, type);
            return i;
          }
          ch = charAt(s, i);
          if (ch >= 0x30 && ch <= 0x39) {
            const [v3, next] = getValue(v2, s, i);
            this.addToSet(value, end, v3, type);
            return next;
          }
          this.addToSet(value, end, v2, type);
          return i;
        }
        this.addToSet(value, end, 1, type);
        return i;
      }
      case 0x2f: {
        // '/'
        if (i + 1 >= s.length || charAt(s, i + 1) === 0x20 || charAt(s, i + 1) === 0x09) {
          throwParse("'/' must be followed by an integer.");
        }
        i++;
        ch = charAt(s, i);
        const v2 = javaParseInt(String.fromCharCode(ch));
        i++;
        if (i >= s.length) {
          checkIncrementRange(v2, type);
          this.addToSet(value, end, v2, type);
          return i;
        }
        ch = charAt(s, i);
        if (ch >= 0x30 && ch <= 0x39) {
          const [v3, next] = getValue(v2, s, i);
          checkIncrementRange(v3, type);
          this.addToSet(value, end, v3, type);
          return next;
        }
        throwParse("Unexpected character after '/'");
      }
    }
    this.addToSet(value, end, 0, type);
    return i + 1;
  }

  private addToSet(value: number, end: number, incrIn: number, type: number): void {
    let incr = incrIn;
    const set = this.set(type);
    switch (type) {
      case FIELD_SECOND:
      case FIELD_MINUTE:
        if ((value < 0 || value > 59 || end > 59) && value !== ALL_SPEC_INT) {
          throwParse('Minute and Second values must be between 0 and 59');
        }
        break;
      case FIELD_HOUR:
        if ((value < 0 || value > 23 || end > 23) && value !== ALL_SPEC_INT) {
          throwParse('Hour values must be between 0 and 23');
        }
        break;
      case FIELD_DAY_OF_MONTH:
        if ((value < 1 || value > 31 || end > 31) && value !== ALL_SPEC_INT && value !== NO_SPEC_INT) {
          throwParse('Day of month values must be between 1 and 31');
        }
        break;
      case FIELD_MONTH:
        if ((value < 1 || value > 12 || end > 12) && value !== ALL_SPEC_INT) {
          throwParse('Month values must be between 1 and 12');
        }
        break;
      case FIELD_DAY_OF_WEEK:
        if ((value === 0 || value > 7 || end > 7) && value !== ALL_SPEC_INT && value !== NO_SPEC_INT) {
          throwParse('Day-of-Week values must be between 1 and 7');
        }
        break;
    }

    if ((incr === 0 || incr === -1) && value !== ALL_SPEC_INT) {
      this.expand(1);
      if (type === FIELD_YEAR && value > MAX_RELEVANT_YEAR) {
        set.add(YEAR_BEYOND); // 单个年份同样记为哨兵（见 MAX_RELEVANT_YEAR）
      } else if (value !== -1) {
        set.add(value);
      } else {
        set.add(NO_SPEC_INT);
      }
      return;
    }

    let startAt = value;
    let stopAt = end;
    if (value === ALL_SPEC_INT && incr <= 0) {
      incr = 1;
      set.add(ALL_SPEC_INT); // 标记，同时照常填值
    }
    switch (type) {
      case FIELD_SECOND:
      case FIELD_MINUTE:
        [stopAt, startAt] = defaultRange(stopAt, startAt, 59, 0);
        break;
      case FIELD_HOUR:
        [stopAt, startAt] = defaultRange(stopAt, startAt, 23, 0);
        break;
      case FIELD_DAY_OF_MONTH:
        [stopAt, startAt] = defaultRange(stopAt, startAt, 31, 1);
        break;
      case FIELD_MONTH:
        [stopAt, startAt] = defaultRange(stopAt, startAt, 12, 1);
        break;
      case FIELD_DAY_OF_WEEK:
        [stopAt, startAt] = defaultRange(stopAt, startAt, 7, 1);
        break;
      case FIELD_YEAR:
        [stopAt, startAt] = defaultRange(stopAt, startAt, this.maxYear, 1970);
        break;
    }

    // 范围的终点小于起点时跨界：加上该字段的最大值，再取模
    let maxValue = -1;
    if (stopAt < startAt) {
      switch (type) {
        case FIELD_SECOND:
        case FIELD_MINUTE:
          maxValue = 60;
          break;
        case FIELD_HOUR:
          maxValue = 24;
          break;
        case FIELD_MONTH:
          maxValue = 12;
          break;
        case FIELD_DAY_OF_WEEK:
          maxValue = 7;
          break;
        case FIELD_DAY_OF_MONTH:
          maxValue = 31;
          break;
        default:
          throwJava('IllegalArgumentException'); // Start year must be less than stop year
      }
      stopAt += maxValue;
    }
    // int 运算：步长很大时与 Java 一样溢出回绕（`| 0`）。年份字段按 expandYear 有界展开；每轮按 Java 这段循环的
    // 迭代次数计入全表达式的预算（年份跳过的区间按跳过的次数计）。
    for (let i = startAt; i <= stopAt; ) {
      if (type === FIELD_YEAR) {
        const [next, done, steps] = this.expandYear(i, stopAt, incr);
        this.expand(steps);
        if (done) {
          return;
        }
        i = next;
        continue;
      }
      this.expand(1);
      if (maxValue === -1) {
        set.add(i);
      } else {
        let i2 = i % maxValue;
        if (i2 === 0 && (type === FIELD_MONTH || type === FIELD_DAY_OF_WEEK || type === FIELD_DAY_OF_MONTH)) {
          i2 = maxValue;
        }
        set.add(i2);
      }
      i = (i + incr) | 0;
    }
  }

  /**
   * 年份字段展开循环的一段，与 Java 的 `for (i = startAt; i <= stopAt; i += incr)` 结果等价：1..2999 的取值照常加入；
   * 大于 2999 的一段记为哨兵，直接跳到这一段最后一个不大于 stopAt 的值再加步长（回绕或结束）；不大于 0 的一段整段
   * 跳过。返回下一轮的 i、是否结束、这一段相当于 Java 的迭代次数（数值都在 2^53 以内，按精确整数计算）。
   */
  private expandYear(i: number, stopAt: number, incr: number): [number, boolean, number] {
    if (i <= 0) {
      const k = Math.floor((1 - i + incr - 1) / incr);
      return [i + k * incr, false, k];
    }
    if (i > MAX_RELEVANT_YEAR) {
      this.years.add(YEAR_BEYOND);
      const k = Math.floor((stopAt - i) / incr);
      const after = i + (k + 1) * incr;
      if (after > 2147483647) {
        return [after | 0, false, k + 1]; // int 溢出回绕为负数，Java 继续循环
      }
      return [0, true, k + 1];
    }
    this.years.add(i);
    return [(i + incr) | 0, false, 1];
  }

  /** 计入展开的迭代次数，超过 MAX_EXPAND_STEPS 时按表达式不正确拒绝。 */
  private expand(steps: number): void {
    this.expandSteps += steps;
    if (this.expandSteps > MAX_EXPAND_STEPS) {
      throwParse('Expression expands too many values');
    }
  }
}

/** CronExpression#isValidExpression。 */
export function validCron(expression: string): boolean {
  try {
    parseCron(expression);
    return true;
  } catch (error) {
    if (error instanceof InvalidCronError) {
      return false;
    }
    throw error;
  }
}

/**
 * new CronExpression(expression)：先按 Locale.US 转大写再解析，不能解析时抛 InvalidCronError。
 * 长度超过 MAX_EXPRESSION_LENGTH 字节时不分词、直接按不正确拒绝。maxYear 只供测试固定 MAX_YEAR。
 */
export function parseCron(expression: string, maxYear: number = DEFAULT_MAX_YEAR): Cron {
  if (Buffer.byteLength(expression, 'utf8') > MAX_EXPRESSION_LENGTH) {
    throw new InvalidCronError('Expression too long');
  }
  const cron = new Cron(expression, maxYear);
  try {
    cron.buildExpression(javaUpperUS(expression));
  } catch (error) {
    if (error instanceof ParseError || error instanceof JavaException) {
      throw new InvalidCronError(error.message);
    }
    throw error;
  }
  return cron;
}

/** String#toUpperCase(Locale.US)：逐码点按 JDK 17 的表映射，其余码点（含未配对的代理项）不变。 */
export function javaUpperUS(text: string): string {
  let out = '';
  for (const char of text) {
    out += javaUpperOf(char.codePointAt(0) as number) ?? char;
  }
  return out;
}

function charAt(s: string, i: number): number {
  if (i < 0 || i >= s.length) {
    throwJava('StringIndexOutOfBoundsException');
  }
  return s.charCodeAt(i);
}

function substring(s: string, begin: number, end: number): string {
  if (begin < 0 || end > s.length || begin > end) {
    throwJava('StringIndexOutOfBoundsException');
  }
  return s.slice(begin, end);
}

/** String#trim：去掉首尾不大于 U+0020 的码元。 */
function javaTrimLow(s: string): string {
  let begin = 0;
  let end = s.length;
  while (begin < end && s.charCodeAt(begin) <= 0x20) {
    begin++;
  }
  while (end > begin && s.charCodeAt(end - 1) <= 0x20) {
    end--;
  }
  return s.slice(begin, end);
}

/** StringTokenizer(s, delims)：按分隔码元切分，跳过空串。 */
function javaTokens(s: string, delims: string): string[] {
  const out: string[] = [];
  let i = 0;
  while (i < s.length) {
    while (i < s.length && delims.includes(s.charAt(i))) {
      i++;
    }
    const start = i;
    while (i < s.length && !delims.includes(s.charAt(i))) {
      i++;
    }
    if (i > start) {
      out.push(s.slice(start, i));
    }
  }
  return out;
}

function skipWhiteSpace(i: number, s: string): number {
  let at = i;
  while (at < s.length && (s.charCodeAt(at) === 0x20 || s.charCodeAt(at) === 0x09)) {
    at++;
  }
  return at;
}

/** s.matches("^L-[0-9]*[W]?")。 */
function isLastDayToken(s: string): boolean {
  return /^L-[0-9]*W?$/.test(s);
}

/** 「#」之后到结尾按 Integer#parseInt 取第几个，必须在 1 到 5 之间。 */
function parseNth(s: string, i: number): number {
  let nth: number;
  try {
    nth = javaParseInt(substring(s, i, s.length));
  } catch (error) {
    if (error instanceof JavaException) {
      throwParse("A numeric value between 1 and 5 must follow the '#' option");
    }
    throw error;
  }
  if (nth < 1 || nth > 5) {
    throwParse("A numeric value between 1 and 5 must follow the '#' option");
  }
  return nth;
}

function checkIncrementRange(incr: number, type: number): void {
  if (incr > 59 && (type === FIELD_SECOND || type === FIELD_MINUTE)) {
    throwParse('Increment >= 60');
  } else if (incr > 23 && type === FIELD_HOUR) {
    throwParse('Increment >= 24');
  } else if (incr > 31 && type === FIELD_DAY_OF_MONTH) {
    throwParse('Increment >= 31');
  } else if (incr > 7 && type === FIELD_DAY_OF_WEEK) {
    throwParse('Increment >= 7');
  } else if (incr > 12 && type === FIELD_MONTH) {
    throwParse('Increment >= 12');
  }
}

function defaultRange(stopAt: number, startAt: number, stopDefault: number, startDefault: number): [number, number] {
  return [
    stopAt === -1 ? stopDefault : stopAt,
    startAt === -1 || startAt === ALL_SPEC_INT ? startDefault : startAt,
  ];
}

/**
 * 从 i 起读连续的 ASCII 数字，拼在 v 之后按 Integer#parseInt 取值；返回值与之后的位置（读到结尾时位置为长度加一，
 * 同 Quartz）。
 */
function getValue(v: number, s: string, start: number): [number, number] {
  let i = start;
  let ch = charAt(s, i);
  let digits = String(v);
  while (ch >= 0x30 && ch <= 0x39) {
    digits += String.fromCharCode(ch);
    i++;
    if (i >= s.length) {
      break;
    }
    ch = charAt(s, i);
  }
  return [javaParseInt(digits), i >= s.length ? i + 1 : i];
}

/**
 * Integer#parseInt(s)：可带一个正负号，数字按 Character#digit(char, 10)（含非 ASCII 的十进制数字），超出 int 范围
 * 或格式不对时抛 NumberFormatException。
 */
export function javaParseInt(s: string): number {
  if (s.length === 0) {
    throwJava('NumberFormatException');
  }
  let negative = false;
  let i = 0;
  let limit = -2147483647;
  const first = s.charCodeAt(0);
  if (first < 0x30) {
    if (first === 0x2d) {
      negative = true;
      limit = -2147483648;
    } else if (first !== 0x2b) {
      throwJava('NumberFormatException');
    }
    if (s.length === 1) {
      throwJava('NumberFormatException');
    }
    i++;
  }
  const multmin = Math.trunc(limit / 10);
  let result = 0;
  while (i < s.length) {
    const digit = javaDigitOf(s.charCodeAt(i));
    i++;
    if (digit < 0 || result < multmin) {
      throwJava('NumberFormatException');
    }
    result *= 10;
    if (result < limit + digit) {
      throwJava('NumberFormatException');
    }
    result -= digit;
  }
  return negative ? result : 0 - result; // 0 - 0 为 +0，避免 -0
}
