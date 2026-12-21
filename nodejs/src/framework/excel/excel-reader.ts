/**
 * Excel 导入（Java `ExcelUtils#read(file, head)`，Apache Fesod + POI）：用 ExcelJS 4.4.0 读取 XLSX。
 *
 * 规则（样板与证据：nodejs/AGENTS.md 第 11 节、`test/excel-compat/exceljs-user.mjs`）：
 * - 读全部工作表（含隐藏的），每个工作表第一行为表头，按表头文字（首尾只去不大于 U+0020 的字符，同 `String#trim`，全角空格、
 *   不换行空格保留）匹配列，重名取第一列，缺少的列为 null；列序与多余列无关；
 * - 数据行：文本首尾同样去掉（Fesod autoTrim），去完为空按空单元格；整行都是空单元格的行跳过；
 * - Long 列读成 `bigint`（不经 `number`）：文本单元格同 `new BigDecimal(文本).longValue()`，数值单元格取 `<v>` 原文按 15 位有效数字、
 *   HALF_UP 舍入再取整，布尔读成 1、0；转换失败时报错并带行列下标（同 `ExcelDataConvertException`）；
 * - 字典列（`DictConvert`）：只认文本单元格的标签，按字典标签反查值再转成 Integer，反查不到为 null；值不是整数时报错；
 * - 空文件返回空列表；任何一个工作表损坏都整体失败，调用方在读取成功之后才写库。
 *
 * 上限：zip 解压总量 256 MB、条目压缩比 100、条目数 1000（`zip-guard.ts`）。
 *
 * 与 Java 的差异：只读 XLSX（zip）。OLE2 文件头（Excel 97-2003 的 BIFF `.xls`，Java 读）按系统异常拒绝并提示另存为 xlsx；
 * 非 zip 的其它内容（Java 按 CSV 读）同样拒绝。
 */
import ExcelJS from 'exceljs';
import type { Cell, CellValue } from 'exceljs';

import { SystemError } from '../common/exception/service-exception.js';
import { javaTrim } from '../common/util/string/string.js';
import type { DictSession } from '../dict/dict-framework-utils.js';
import { javaDigitOf } from '../job/java-chars.js';
import { numberSourceOf } from './exceljs-number-source.js';
import { checkZip } from './zip-guard.js';

/** 导入文件读取、转换失败（Java 为 Fesod、POI 的异常，落到统一的系统异常响应）。行列下标从 0 起，行含表头。 */
export class ExcelReadError extends SystemError {
  constructor(
    message: string,
    readonly rowIndex?: number,
    readonly columnIndex?: number,
    options?: { cause?: unknown },
  ) {
    super(message, options);
    this.name = 'ExcelReadError';
  }
}

export type ReadField =
  | { readonly key: string; readonly head: string; readonly type: 'string' }
  | { readonly key: string; readonly head: string; readonly type: 'long' }
  | { readonly key: string; readonly head: string; readonly type: 'dictInteger'; readonly dictType: string };

type FieldValue<E extends ReadField> = E extends { type: 'string' } ? string | null : E extends { type: 'long' } ? bigint | null : number | null;

/** 一行导入数据：字段名到值（String、Long、字典 Integer，缺失为 null）。 */
export type ReadRow<F extends readonly ReadField[]> = { [E in F[number] as E['key']]: FieldValue<E> };

// ========== 文本与数值 ==========

/** 去首尾后为空按 null（Fesod autoTrim 与 ReadCellData#checkEmpty）。 */
function emptyToNull(text: string | null): string | null {
  if (text === null) {
    return null;
  }
  const trimmed = javaTrim(text);
  return trimmed === '' ? null : trimmed;
}

/** 数值转文本：整数不带小数与指数（Java BigDecimal#toPlainString 的整数部分），其余用 JS 最短表示。 */
function numberText(n: number): string {
  return Number.isInteger(n) ? BigInt(n).toString() : String(n);
}

function formulaResult(value: CellValue): CellValue {
  return value !== null && typeof value === 'object' && !(value instanceof Date) && ('formula' in value || 'sharedFormula' in value)
    ? ((value as { result?: CellValue }).result ?? null)
    : value;
}

/** 单元格的原始值转成文本（ExcelJS 的 value 可能是字符串、数字、布尔、Date、富文本、公式、超链接、错误）。 */
function cellText(value: CellValue): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'number') {
    return numberText(value);
  }
  if (typeof value === 'boolean') {
    return String(value).toUpperCase();
  }
  if (value instanceof Date) {
    return value.toISOString();
  }
  if ('richText' in value && Array.isArray(value.richText)) {
    return value.richText.map((run) => run.text).join('');
  }
  if ('formula' in value || 'sharedFormula' in value) {
    return cellText(formulaResult(value));
  }
  if ('text' in value) {
    return cellText(value.text as CellValue);
  }
  if ('error' in value) {
    return value.error;
  }
  return String(value);
}

interface JavaDecimal {
  readonly negative: boolean;
  /** 去掉小数点后的数字串（ASCII 数字）。 */
  readonly digits: string;
  /** 数值 = 数字串 × 10^-scale。 */
  readonly scale: bigint;
}

const INT_MIN = -(2n ** 31n);
const INT_MAX = 2n ** 31n - 1n;

/** BigDecimal#parseExp：可选正负号、至少一位数字，去前导零后不超过 10 位。 */
function javaExponent(text: string): bigint {
  let i = 0;
  let negative = false;
  if (text[0] === '-' || text[0] === '+') {
    negative = text[0] === '-';
    i = 1;
  }
  let rest = text.slice(i);
  if (rest === '') {
    throw new Error('指数没有数字');
  }
  while (rest.length > 10 && javaDigitOf(rest.charCodeAt(0)) === 0) {
    rest = rest.slice(1);
  }
  if (rest.length > 10) {
    throw new Error('指数位数过多');
  }
  let value = 0n;
  for (let j = 0; j < rest.length; j++) {
    const digit = javaDigitOf(rest.charCodeAt(j));
    if (digit < 0) {
      throw new Error('指数含非数字');
    }
    value = value * 10n + BigInt(digit);
  }
  return negative ? -value : value;
}

/**
 * JDK 17 `new BigDecimal(text)` 的语法：可选正负号，数字（Character#digit 认的各种十进制数字，含全角）中至多一个小数点，
 * 可选 e/E 指数（指数去前导零后不超过 10 位、标度在 int 范围内）。不符合时抛错，对应 NumberFormatException。
 */
function parseJavaDecimal(text: string): JavaDecimal {
  let i = 0;
  let negative = false;
  if (text[0] === '-' || text[0] === '+') {
    negative = text[0] === '-';
    i = 1;
  }
  let digits = '';
  let fractionDigits = 0;
  let dot = false;
  let exponent = 0n;
  for (; i < text.length; i++) {
    const c = text.charCodeAt(i);
    const digit = javaDigitOf(c);
    if (digit >= 0) {
      digits += digit;
      if (dot) {
        fractionDigits++;
      }
    } else if (c === 0x2e) {
      if (dot) {
        throw new Error('多个小数点');
      }
      dot = true;
    } else if (c === 0x65 || c === 0x45) {
      exponent = javaExponent(text.slice(i + 1));
      break;
    } else {
      throw new Error(`字符 ${text[i]} 不是数字、小数点或指数符号`);
    }
  }
  if (digits === '') {
    throw new Error('没有数字');
  }
  const scale = BigInt(fractionDigits) - exponent;
  if (scale > INT_MAX || scale < INT_MIN) {
    throw new Error('标度超出范围');
  }
  return { negative, digits, scale };
}

/** BigDecimal#longValue：舍去小数部分，超出 Long 时取低 64 位（不报错）。 */
function longValueOf({ negative, digits, scale }: JavaDecimal): bigint {
  if (scale <= -64n) {
    // 至少乘 10^64，低 64 位全为 0（JDK 同样走这条快路径）
    return 0n;
  }
  let magnitude: bigint;
  if (scale >= 0n) {
    const keep = digits.length - Number(scale);
    magnitude = keep <= 0 ? 0n : BigInt(digits.slice(0, keep));
  } else {
    magnitude = BigInt(digits) * 10n ** -scale;
  }
  return BigInt.asIntN(64, negative ? -magnitude : magnitude);
}

/** `new BigDecimal(文本).longValue()`（Fesod LongStringConverter）。 */
export function javaLongValue(text: string): bigint {
  return longValueOf(parseJavaDecimal(text));
}

/**
 * BigDecimal#round(new MathContext(15, HALF_UP))（Fesod EXCEL_MATH_CONTEXT）：有效数字超过 15 位时保留前 15 位，
 * 第 16 位不小于 5 则绝对值进 1（逢 5 远离 0），标度相应减小。进位成 10^15 时 BigDecimal 会再约去一位，数值不变。
 */
function roundExcelPrecision({ negative, digits, scale }: JavaDecimal): JavaDecimal {
  const significant = digits.replace(/^0+/, '');
  if (significant.length <= 15) {
    return { negative, digits, scale };
  }
  let unscaled = BigInt(significant.slice(0, 15));
  if (significant.charCodeAt(15) >= 0x35) {
    unscaled += 1n;
  }
  return { negative, digits: unscaled.toString(), scale: scale - BigInt(significant.length - 15) };
}

/**
 * 数值单元格（含公式的数值缓存值）的 `<v>` 原文；不是数值时为 undefined。ExcelJS 给出 number 却没有记到原文说明内部结构
 * 与预期不符，直接报错（不是转换失败），不退回 double。
 */
function numberSource(cell: Cell): string | undefined {
  if (typeof formulaResult(cell.value) !== 'number') {
    return undefined;
  }
  const source = numberSourceOf(cell);
  if (source === undefined) {
    throw new Error(`单元格 ${cell.address} 是数值，但没有取到 <v> 原文`);
  }
  return source;
}

/**
 * Long 列：文本单元格经 LongStringConverter（new BigDecimal(文本).longValue()，不舍入）；数值经 LongNumberConverter，
 * 取读取时已按原文舍入到 15 位的 BigDecimal 再 longValue；布尔经 LongBooleanConverter。
 */
function convertLong(field: ReadField, cell: Cell, rowIndex: number, columnIndex: number): bigint | null {
  const text = emptyToNull(cellText(cell.value));
  if (text === null) {
    return null;
  }
  const source = numberSource(cell);
  if (source !== undefined) {
    // 原文不是 BigDecimal 语法时 Java 整体读取失败（不是转换失败），所以不包成带行列的转换错误
    return longValueOf(roundExcelPrecision(parseJavaDecimal(source)));
  }
  try {
    const raw = formulaResult(cell.value);
    return typeof raw === 'boolean' ? (raw ? 1n : 0n) : javaLongValue(text);
  } catch (error) {
    throw new ExcelReadError(
      `第 ${rowIndex + 1} 行「${field.head}」列不是数字：${text}（${(error as Error).message}）`,
      rowIndex,
      columnIndex,
      { cause: error },
    );
  }
}

/** DictConvert#convertToJavaData 的 `Convert.convert(Integer.class, value)`：值不是整数时 hutool 抛异常（系统异常）。 */
function dictValueToInteger(dictType: string, value: string): number {
  if (/^[+-]?\d+$/.test(value)) {
    const parsed = BigInt(value);
    if (parsed >= INT_MIN && parsed <= INT_MAX) {
      return Number(parsed);
    }
  }
  throw new ExcelReadError(`字典 ${dictType} 的值 ${value} 不能转换为 Integer`);
}

/** DictConvert 读取：只认文本单元格（`ReadCellData#getStringValue`，数值与布尔单元格没有字符串值）。 */
function dictLabel(cell: Cell): string | null {
  const value = formulaResult(cell.value);
  if (typeof value === 'string' || (value !== null && typeof value === 'object' && 'richText' in value)) {
    return emptyToNull(cellText(value));
  }
  return null;
}

// ========== 读取 ==========

/** OLE2 复合文档文件头：Excel 97-2003（BIFF）、加密的 OOXML 等。 */
const OLE2_MAGIC = Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]);

/**
 * `ExcelUtils.read(file, head)`：空文件返回空列表。`fields` 里的类型决定列的转换；字段按 `key` 放入结果行。
 * 调用方应在读取成功之后才写库（任何一个工作表损坏都整体失败）。
 */
export async function readExcel<const F extends readonly ReadField[]>(
  content: Buffer,
  fields: F,
  dicts: DictSession,
): Promise<Array<ReadRow<F>>> {
  if (content.length === 0) {
    return [];
  }
  if (content.length >= OLE2_MAGIC.length && content.subarray(0, OLE2_MAGIC.length).equals(OLE2_MAGIC)) {
    throw new ExcelReadError('不支持 Excel 97-2003（.xls）格式或加密文件，请另存为 .xlsx 后重新导入');
  }
  const workbook = new ExcelJS.Workbook();
  try {
    await checkZip(content);
    await workbook.xlsx.load(content as unknown as Parameters<typeof workbook.xlsx.load>[0]);
  } catch (error) {
    throw new ExcelReadError(`Excel 文件无法解析，只支持 xlsx 格式：${(error as Error).message}`, undefined, undefined, { cause: error });
  }
  const result: Array<Record<string, string | bigint | number | null>> = [];
  for (const sheet of workbook.worksheets) {
    const columns = new Map<string, number>();
    sheet.getRow(1).eachCell({ includeEmpty: false }, (cell, col) => {
      const head = emptyToNull(cellText(cell.value));
      if (head !== null && !columns.has(head)) {
        columns.set(head, col);
      }
    });
    for (let r = 2; r <= sheet.rowCount; r++) {
      const row = sheet.getRow(r);
      // Fesod 先 autoTrim 再判断空行：只有空白字符的行也算空行
      let hasValue = false;
      row.eachCell({ includeEmpty: false }, (cell) => {
        if (emptyToNull(cellText(cell.value)) !== null) {
          hasValue = true;
        }
      });
      if (!hasValue) {
        continue;
      }
      const item: Record<string, string | bigint | number | null> = {};
      for (const field of fields) {
        const col = columns.get(field.head);
        if (col === undefined) {
          item[field.key] = null;
          continue;
        }
        const cell = row.getCell(col);
        if (field.type === 'dictInteger') {
          const label = dictLabel(cell);
          const value = await dicts.parseDictDataValue(field.dictType, label);
          item[field.key] = value === null ? null : dictValueToInteger(field.dictType, value);
        } else if (field.type === 'long') {
          item[field.key] = convertLong(field, cell, r - 1, col - 1);
        } else {
          item[field.key] = emptyToNull(cellText(cell.value));
        }
      }
      result.push(item);
    }
  }
  return result as Array<ReadRow<F>>;
}
