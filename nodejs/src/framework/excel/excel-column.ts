/**
 * 导出的列定义：对应 Java VO 上的 `@ExcelProperty`（表头与声明顺序）以及字段类型决定的单元格类型，写出规则见
 * `excel-writer.ts`。
 *
 * - String：文本；Long：写成文本（`ExcelUtils` 的 LongStringConverter，避免超出 2^53 丢精度）；Integer：数值；
 *   LocalDateTime：日期序列值（格式 `yyyy-MM-dd HH:mm:ss`）；
 * - 字典列（`DictConvert` + `@DictFormat`）：写标签，找不到写空串；值为 null 时 Fesod 不调用转换器，为空单元格；
 * - 值为 null 的 String、Long、Integer、LocalDateTime：空单元格。
 */
import type { LocalDate } from '../common/util/date/local-date.js';
import type { DictSession, DictValue } from '../dict/dict-framework-utils.js';
import { type LocalDateTime, localDateTimeOf, parseWallTime, type WallClock } from './local-date-time.js';

/** 一个单元格（Fesod 写入时的类型）。 */
export type ExcelCell =
  | { readonly kind: 'blank' }
  | { readonly kind: 'text'; readonly text: string }
  | { readonly kind: 'number'; readonly value: number }
  | { readonly kind: 'boolean'; readonly value: boolean }
  | { readonly kind: 'date' | 'time' | 'datetime'; readonly value: LocalDateTime };

export const BLANK: ExcelCell = { kind: 'blank' };

/** 生成单元格时用到的请求内资源。 */
export interface ExcelWriteContext {
  /** 字典标签查找（请求内缓存）。 */
  readonly dicts: DictSession;
  /** 服务端时区的墙上时间（`ZoneClock` 满足）。 */
  readonly clock: WallClock;
}

export interface ExcelColumn<T> {
  /** 表头文字（`@ExcelProperty` 的 value）。 */
  readonly head: string;
  cell(row: T, context: ExcelWriteContext): ExcelCell | Promise<ExcelCell>;
}

/** 一个导出的工作表：文件名、工作表名与列（`ExcelUtils.write(response, filename, sheetName, head, list)` 的参数）。 */
export interface ExcelSheetDef<T> {
  readonly fileName: string;
  readonly sheetName: string;
  readonly columns: readonly ExcelColumn<T>[];
}

/** Java String 字段。 */
export function stringColumn<T>(head: string, get: (row: T) => string | null | undefined): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const value = get(row);
      return value === null || value === undefined ? BLANK : { kind: 'text', text: value };
    },
  };
}

/** Java Long 字段：写成十进制文本。 */
export function longColumn<T>(head: string, get: (row: T) => bigint | number | null | undefined): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const value = get(row);
      return value === null || value === undefined ? BLANK : { kind: 'text', text: String(value) };
    },
  };
}

/** Java Integer、Short、Byte 与小数：数值单元格。 */
export function integerColumn<T>(head: string, get: (row: T) => number | null | undefined): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const value = get(row);
      return value === null || value === undefined ? BLANK : { kind: 'number', value };
    },
  };
}

/** Java LocalDateTime 字段：行里是库里读出的 Date（按服务端时区换算墙上时间）或已有的墙上时间。 */
export function dateTimeColumn<T>(head: string, get: (row: T) => Date | LocalDateTime | null | undefined): ExcelColumn<T> {
  return {
    head,
    cell: (row, context) => {
      const value = get(row);
      if (value === null || value === undefined) {
        return BLANK;
      }
      return { kind: 'datetime', value: value instanceof Date ? localDateTimeOf(value, context.clock) : value };
    },
  };
}

/** `@ExcelProperty(converter = DictConvert.class)` + `@DictFormat(dictType)`：按 `String.valueOf(值)` 找标签。 */
export function dictColumn<T>(head: string, dictType: string, get: (row: T) => DictValue | null | undefined): ExcelColumn<T> {
  return {
    head,
    cell: async (row, context) => {
      const value = get(row);
      if (value === null || value === undefined) {
        return BLANK;
      }
      // DictConvert#convertToExcelData：找不到标签时写空串
      return { kind: 'text', text: (await context.dicts.parseDictDataLabel(dictType, value)) ?? '' };
    },
  };
}

/** Java Boolean 写布尔值；有字典的字段走 dictColumn。 */
export function booleanColumn<T>(head: string, get: (row: T) => boolean | null): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const value = get(row);
      return value === null ? BLANK : { kind: 'boolean', value };
    },
  };
}

/** Fesod 的 LocalDate 只显示日期。 */
export function dateColumn<T>(head: string, get: (row: T) => LocalDate | null): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const date = get(row);
      return date === null ? BLANK : { kind: 'date', value: { ...date, hour: 0, minute: 0, second: 0, nano: 0 } };
    },
  };
}

/** Fesod 的 LocalTime 以 1970-01-01 为基准，只显示时分秒。 */
export function timeColumn<T>(head: string, get: (row: T) => string | null): ExcelColumn<T> {
  return {
    head,
    cell: (row) => {
      const value = get(row);
      return value === null ? BLANK : { kind: 'time', value: parseWallTime(`1970-01-01 ${value}`) };
    },
  };
}

/** MultiDictConvert：沿用输入顺序，空成员略过，任意值没有标签时整格写空串。 */
export function multiDictColumn<T>(head: string, dictType: string, get: (row: T) => readonly (DictValue | null)[] | null): ExcelColumn<T> {
  return {
    head,
    cell: async (row, context) => {
      const values = get(row);
      if (values === null) {
        return BLANK;
      }
      const labels: string[] = [];
      for (const value of values) {
        if (value === null || String(value).trim() === '') {
          continue;
        }
        const label = await context.dicts.parseDictDataLabel(dictType, String(value).trim());
        if (label === null) {
          return { kind: 'text', text: '' };
        }
        labels.push(label);
      }
      return { kind: 'text', text: labels.join('、') };
    },
  };
}
