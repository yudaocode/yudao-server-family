// 用 ExcelJS 4.4.0 复现 Java 基线 ExcelUtils 的用户导入读取与模板、导出写入（选型兼容性测试用，不是 src/ 的实现）。
// 读取：按表头文字（去首尾 <= U+0020 的字符，同 Java String#trim）匹配列、读全部工作表、跳过全空行、文本同样去首尾
// （Fesod autoTrim），字典按标签取值、取不到为 null；Long 列同 Fesod 的 new BigDecimal(文本).longValue()，读成 bigint
// （同本仓库 Long 标识用 bigint 的规范，不经 number），数值单元格用 <v> 原文（见「数值单元格的 <v> 原文」）。
// 写入：表头宋体 14 号加粗、25% 灰（indexed 22）、居中换行、细边框；
// Long 写文本，Integer 写数值，LocalDateTime 写 yyyy-MM-dd HH:mm:ss 的日期序列值（POI DateUtil.getExcelDate），null 写空
// 单元格，字典值找不到写空串；列宽为最长 UTF-8 字节数加 2（日期按 LocalDateTime#toString），上限 255。
import { createRequire } from 'node:module';

import ExcelJS from 'exceljs';

import { javaDigitOf } from '../../src/framework/job/java-chars.ts';
import { checkZip } from './zip-guard.mjs';

export const DICTS = {
  system_user_sex: new Map([
    ['男', '1'],
    ['女', '2'],
  ]),
  common_status: new Map([
    ['开启', '0'],
    ['关闭', '1'],
  ]),
  // 登录日志导出用到的两项（种子数据的标签，同共享样例 login-log.xlsx 的 Java 字典替身）
  system_login_type: new Map([['账号登录', '100']]),
  system_login_result: new Map([['账号或密码不正确', '10']]),
};

/** UserImportExcelVO 的字段：表头、类型、字典。 */
export const USER_IMPORT_FIELDS = [
  { key: 'username', head: '登录名称', type: 'string' },
  { key: 'nickname', head: '用户名称', type: 'string' },
  { key: 'deptId', head: '部门编号', type: 'long' },
  { key: 'email', head: '用户邮箱', type: 'string' },
  { key: 'mobile', head: '手机号码', type: 'string' },
  { key: 'sex', head: '用户性别', type: 'dict', dict: 'system_user_sex' },
  { key: 'status', head: '账号状态', type: 'dict', dict: 'common_status' },
];

/** UserRespVO 导出的列（@ExcelIgnoreUnannotated 下带 @ExcelProperty 的字段，声明顺序）。 */
export const USER_EXPORT_FIELDS = [
  { key: 'id', head: '用户编号', type: 'long' },
  { key: 'username', head: '用户名称', type: 'string' },
  { key: 'nickname', head: '用户昵称', type: 'string' },
  { key: 'deptName', head: '部门名称', type: 'string' },
  { key: 'email', head: '用户邮箱', type: 'string' },
  { key: 'mobile', head: '手机号码', type: 'string' },
  { key: 'sex', head: '用户性别', type: 'dict', dict: 'system_user_sex' },
  { key: 'status', head: '帐号状态', type: 'dict', dict: 'common_status' },
  { key: 'loginIp', head: '最后登录IP', type: 'string' },
  { key: 'loginDate', head: '最后登录时间', type: 'datetime' },
];

/** LoginLogRespVO 导出的列（@ExcelIgnoreUnannotated 下带 @ExcelProperty 的字段，声明顺序；userId、userType、traceId 不导出）。 */
export const LOGIN_LOG_FIELDS = [
  { key: 'id', head: '日志主键', type: 'long' },
  { key: 'logType', head: '日志类型', type: 'dict', dict: 'system_login_type' },
  { key: 'username', head: '用户账号', type: 'string' },
  { key: 'result', head: '登录结果', type: 'dict', dict: 'system_login_result' },
  { key: 'userIp', head: '登录 IP', type: 'string' },
  { key: 'userAgent', head: '浏览器 UA', type: 'string' },
  { key: 'createTime', head: '登录时间', type: 'datetime' },
];

/** 与共享样例 login-log.xlsx 及 JavaExcel#loginLogRows 相同的一行：超出 2^53 的编号、两项字典、闰日时间。 */
export const LOGIN_LOG_ROWS = [
  {
    id: 9007199254740993n,
    logType: 100,
    username: 'excel-test',
    result: 10,
    userIp: '127.0.0.1',
    userAgent: 'Family Excel Test',
    createTime: [2024, 2, 29, 12, 34, 56],
  },
];

/** java.net.URLEncoder#encode(文本, UTF-8)：空格为 `+`，只保留字母数字与 `.-*_`。 */
export function javaUrlEncode(text) {
  return encodeURIComponent(text)
    .replace(/[!'()~]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`)
    .replaceAll('%20', '+');
}

/** ExcelUtils#write 设置的两个响应头（Content-Disposition 用 URLEncoder 编码的文件名，Content-Type 固定）。 */
export function excelDownloadHeaders(filename) {
  return { 'Content-Disposition': `attachment;filename=${javaUrlEncode(filename)}`, contentType: 'application/vnd.ms-excel;charset=UTF-8' };
}

// ========== 数值单元格的 <v> 原文 ==========
// Fesod 2.1.0 CellTagHandler#endElement 对数值单元格（t 缺省或为 n，含公式的数值缓存值）取 <v> 原文
// new BigDecimal(原文).round(EXCEL_MATH_CONTEXT)（15 位有效数字、HALF_UP），再交给转换器。ExcelJS 4.4.0 在
// CellXform#parseClose 里 parseFloat，公开 API 只给 double：第 16 位有效数字起，double 的舍入（9123456789012345 读成
// 9123456789012344）或它的最短十进制表示（31234567890123446 的 double 打印为 31234567890123450）都可能改动舍入位，
// 再舍入到 15 位就与 Java 不同。这里在 parseFloat 之前取下原文，随单元格模型经 Cell#model 记到该单元格上。
// 依赖 4.4.0 的内部结构（package.json 固定版本），版本不符时直接报错，不退回 double。
const require = createRequire(import.meta.url);
const EXCELJS_VERSION = require('exceljs/package.json').version;
if (EXCELJS_VERSION !== '4.4.0') {
  throw new Error(`数值原文的读取依赖 ExcelJS 4.4.0 内部结构，当前是 ${EXCELJS_VERSION}`);
}
const CellXform = require('exceljs/lib/xlsx/xform/sheet/cell-xform.js');
const Cell = require('exceljs/lib/doc/cell.js');
const NUMBER_SOURCE = Symbol('numberSource');
/** 单元格 → 读取时 <v> 的原文（只有 ExcelJS 按数值 parseFloat 的单元格才有）。 */
const numberSources = new WeakMap();

const parseClose = CellXform.prototype.parseClose;
CellXform.prototype.parseClose = function parseCloseKeepingNumberText(name) {
  // 进入 parseClose('c') 时 model.value 仍是 <v> 的原文（saxes 已解码实体）；t 缺省或为 n 时原实现按数值 parseFloat
  const source = name === 'c' && (this.t === undefined || this.t === 'n') && typeof this.model.value === 'string' ? this.model.value : undefined;
  const result = parseClose.call(this, name);
  if (source !== undefined) {
    this.model[NUMBER_SOURCE] = source;
  }
  return result;
};
const cellModel = Object.getOwnPropertyDescriptor(Cell.prototype, 'model');
if (!cellModel?.set) {
  throw new Error('ExcelJS Cell#model 不是访问器，无法记录数值原文');
}
Object.defineProperty(Cell.prototype, 'model', {
  ...cellModel,
  set(value) {
    cellModel.set.call(this, value);
    if (value?.[NUMBER_SOURCE] === undefined) {
      numberSources.delete(this);
    } else {
      numberSources.set(this, value[NUMBER_SOURCE]);
    }
  },
});

// ========== 读取 ==========

/** 单元格的原始值转成文本（ExcelJS 的 value 可能是字符串、数字、布尔、Date、富文本、公式、超链接、错误）。 */
function cellText(value) {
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
  if (Array.isArray(value.richText)) {
    return value.richText.map((run) => run.text).join('');
  }
  if ('formula' in value || 'sharedFormula' in value) {
    return cellText(value.result ?? null);
  }
  if ('text' in value) {
    return cellText(value.text);
  }
  if ('error' in value) {
    return value.error;
  }
  return String(value);
}

/** 数值转文本：整数不带小数与指数（Java BigDecimal#toPlainString 的整数部分），其余用 JS 最短表示。 */
function numberText(n) {
  if (Number.isInteger(n)) {
    return BigInt(n).toString();
  }
  return String(n);
}

/** Java String#trim：只去首尾 <= U+0020 的字符（JS trim 还会去全角空格、不换行空格）。 */
function javaTrim(text) {
  let start = 0;
  let end = text.length;
  while (start < end && text.charCodeAt(start) <= 0x20) {
    start++;
  }
  while (end > start && text.charCodeAt(end - 1) <= 0x20) {
    end--;
  }
  return text.slice(start, end);
}

function emptyToNull(text) {
  if (text === null) {
    return null;
  }
  const trimmed = javaTrim(text);
  return trimmed === '' ? null : trimmed;
}

/** 转换失败：rowIndex、columnIndex 为 0 起的下标（行含表头），同 Fesod ExcelDataConvertException。 */
export class ExcelReadError extends Error {
  constructor(message, rowIndex, columnIndex) {
    super(message);
    this.rowIndex = rowIndex;
    this.columnIndex = columnIndex;
  }
}

const INT_MIN = -(2n ** 31n);
const INT_MAX = 2n ** 31n - 1n;

/**
 * JDK 17 new BigDecimal(text).longValue()：可选正负号，数字（Character#digit 认的各种十进制数字，含全角）中至多一个小数点，
 * 可选 e/E 指数（指数去前导零后不超过 10 位、标度在 int 范围内）；舍去小数部分，超出 Long 时取低 64 位（不报错）。
 * 不符合时抛错，对应 NumberFormatException。
 */
export function javaLongValue(text) {
  return longValueOf(parseJavaDecimal(text));
}

/** new BigDecimal(text) 的语法：返回符号、去掉小数点后的数字串（ASCII 数字）与标度（数值 = 数字串 × 10^-标度）。 */
function parseJavaDecimal(text) {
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

/** BigDecimal#longValue：舍去小数部分，超出 Long 时取低 64 位。 */
function longValueOf({ negative, digits, scale }) {
  if (scale <= -64n) {
    // 至少乘 10^64，低 64 位全为 0（JDK 同样走这条快路径）
    return 0n;
  }
  let magnitude;
  if (scale >= 0n) {
    const keep = digits.length - Number(scale);
    magnitude = keep <= 0 ? 0n : BigInt(digits.slice(0, keep));
  } else {
    magnitude = BigInt(digits) * 10n ** -scale;
  }
  return BigInt.asIntN(64, negative ? -magnitude : magnitude);
}

/** BigDecimal#parseExp：可选正负号、至少一位数字，去前导零后不超过 10 位。 */
function javaExponent(text) {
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
 * BigDecimal#round(new MathContext(15, HALF_UP))（Fesod EXCEL_MATH_CONTEXT）：有效数字超过 15 位时保留前 15 位，
 * 第 16 位不小于 5 则绝对值进 1（逢 5 远离 0），标度相应减小。进位成 10^15 时 BigDecimal 会再约去一位，数值不变。
 */
function roundExcelPrecision({ negative, digits, scale }) {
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

const formulaResult = (value) =>
  value !== null && typeof value === 'object' && ('formula' in value || 'sharedFormula' in value) ? value.result : value;

/**
 * 数值单元格（含公式的数值缓存值）的 <v> 原文；不是数值时为 undefined。ExcelJS 给出 number 却没有记到原文说明内部结构
 * 与预期不符，直接报错（不是转换失败），不退回 double。
 */
function numberSourceOf(cell) {
  if (typeof formulaResult(cell.value) !== 'number') {
    return undefined;
  }
  const source = numberSources.get(cell);
  if (source === undefined) {
    throw new Error(`单元格 ${cell.address} 是数值，但没有取到 <v> 原文`);
  }
  return source;
}

/**
 * Long 列：文本单元格经 LongStringConverter（new BigDecimal(文本).longValue()，不舍入）；数值经 LongNumberConverter，
 * 取读取时已按原文舍入到 15 位的 BigDecimal 再 longValue；布尔经 LongBooleanConverter。
 */
function convertLong(cell, text) {
  const raw = formulaResult(cell.value);
  if (typeof raw === 'boolean') {
    return raw ? 1n : 0n;
  }
  return javaLongValue(text);
}

/**
 * 数值单元格的 Long：原文在读取阶段就舍入（Fesod 在 SAX 处理里 new BigDecimal(原文)），原文不是 BigDecimal 语法时
 * Java 整体读取失败而不是转换失败，所以解析原文的错误不包成 ExcelReadError。
 */
function numberLong(source) {
  return longValueOf(roundExcelPrecision(parseJavaDecimal(source)));
}

function convert(field, cell, rowIndex, columnIndex) {
  const value = cell.value;
  if (field.type === 'dict') {
    // DictConvert：readCellData.getStringValue()，数值单元格没有字符串值
    const label = typeof value === 'string' || value?.richText ? emptyToNull(cellText(value)) : null;
    if (label === null) {
      return null;
    }
    const mapped = DICTS[field.dict].get(label);
    return mapped === undefined ? null : Number(mapped);
  }
  const text = emptyToNull(cellText(value));
  if (text === null) {
    return null;
  }
  if (field.type === 'long') {
    const source = numberSourceOf(cell);
    if (source !== undefined) {
      return numberLong(source);
    }
    try {
      return convertLong(cell, text);
    } catch (error) {
      throw new ExcelReadError(`第 ${rowIndex + 1} 行「${field.head}」列不是数字：${text}（${error.message}）`, rowIndex, columnIndex);
    }
  }
  return text;
}

/**
 * ExcelUtils.read(MultipartFile, UserImportExcelVO.class) 的 ExcelJS 版本：空文件返回空列表；guard 为真时先做 zip 限额检查。
 */
export async function readUserImport(buffer, { guard = true } = {}) {
  if (buffer.length === 0) {
    return [];
  }
  if (guard) {
    await checkZip(buffer);
  }
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(buffer);
  const rows = [];
  for (const sheet of workbook.worksheets) {
    const header = sheet.getRow(1);
    const columns = new Map();
    header.eachCell({ includeEmpty: false }, (cell, col) => {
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
      const item = {};
      for (const field of USER_IMPORT_FIELDS) {
        const col = columns.get(field.head);
        item[field.key] = col === undefined ? null : convert(field, row.getCell(col), r - 1, col - 1);
      }
      rows.push(item);
    }
  }
  return rows;
}

// ========== 写入 ==========

const HEAD_STYLE = {
  font: { name: '宋体', size: 14, bold: true },
  fill: { type: 'pattern', pattern: 'solid', fgColor: { indexed: 22 } },
  alignment: { horizontal: 'center', vertical: 'middle', wrapText: true },
  border: { top: { style: 'thin' }, bottom: { style: 'thin' }, left: { style: 'thin' }, right: { style: 'thin' } },
};

function utf8Length(text) {
  return Buffer.byteLength(text, 'utf8');
}

/** 一行的单元格值与列宽依据（Fesod 写入时的类型）。 */
function cellFor(field, row) {
  const value = row[field.key];
  if (field.type === 'dict') {
    if (value === null || value === undefined) {
      return { value: '', width: 0 };
    }
    const label = [...DICTS[field.dict]].find(([, v]) => v === String(value))?.[0] ?? '';
    return { value: label, width: utf8Length(label) };
  }
  if (value === null || value === undefined) {
    return { value: null, width: -1 };
  }
  if (field.type === 'long') {
    const text = String(value);
    return { value: text, width: utf8Length(text) };
  }
  if (field.type === 'datetime') {
    // value 为 [年, 月, 日, 时, 分, 秒] 的 LocalDateTime（秒精度，年份 1000–9999）。Fesod 把 LocalDateTime 直接交给 POI
    // XSSFCell#setCellValue(LocalDateTime)，与时区无关；这里逐步照 POI 5.5.1 DateUtil.getExcelDate（1900 日期系统）：
    // 1900 年以前（1899-12-31 除外）为 -1；否则 当天毫秒 / 86400000 + 自 1899-12-31 起的天数，结果不小于 60 再加 1（1900-02-29），
    // 运算顺序相同才逐位相同。传 Date 时 ExcelJS 用 毫秒 / 86400000 + 25569，末位会差。列宽同 LocalDateTime#toString（秒为 0 时不带秒）
    const [y, mo, d, h, mi, s] = value;
    const pad = (n) => String(n).padStart(2, '0');
    const text = `${y}-${pad(mo)}-${pad(d)}T${pad(h)}:${pad(mi)}${s > 0 ? `:${pad(s)}` : ''}`;
    let serial = -1;
    if (y >= 1900 || (y === 1899 && mo === 12 && d === 31)) {
      const fraction = (((h * 60.0 + mi) * 60.0 + s) * 1000.0) / 86_400_000;
      serial = fraction + (Date.UTC(y, mo - 1, d) - Date.UTC(1899, 11, 31)) / 86_400_000;
      if (serial >= 60) {
        serial += 1;
      }
    }
    return { value: serial, numFmt: 'yyyy-MM-dd HH:mm:ss', width: utf8Length(text) };
  }
  const text = String(value);
  return { value: text, width: utf8Length(text) };
}

export async function writeSheet(sheetName, fields, rows) {
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet(sheetName);
  const widths = fields.map((field) => utf8Length(field.head) + 2);
  const headRow = sheet.getRow(1);
  fields.forEach((field, i) => {
    const cell = headRow.getCell(i + 1);
    cell.value = field.head;
    Object.assign(cell, structuredClone(HEAD_STYLE));
  });
  rows.forEach((row, r) => {
    const excelRow = sheet.getRow(r + 2);
    fields.forEach((field, i) => {
      const { value, numFmt, width } = cellFor(field, row);
      const cell = excelRow.getCell(i + 1);
      if (value !== null) {
        cell.value = value;
        if (numFmt) {
          cell.numFmt = numFmt;
        }
      } else {
        // Fesod 对 null 字段写 BLANK 单元格；ExcelJS 只输出带样式的空单元格，给正文默认字体
        cell.font = { name: 'Calibri', size: 11 };
      }
      if (width >= 0) {
        widths[i] = Math.max(widths[i], Math.min(width + 2, 255));
      }
    });
  });
  widths.forEach((width, i) => {
    sheet.getColumn(i + 1).width = width;
  });
  return Buffer.from(await workbook.xlsx.writeBuffer());
}

export const TEMPLATE_ROWS = [
  { username: 'yunai', deptId: 1n, email: 'yunai@iocoder.cn', mobile: '15601691300', nickname: '芋道', status: 0, sex: 1 },
  { username: 'yuanma', deptId: 2n, email: 'yuanma@iocoder.cn', mobile: '15601701300', nickname: '源码', status: 1, sex: 2 },
];

export const EXPORT_ROWS = [
  {
    id: 1n,
    username: 'admin',
    nickname: '芋道源码',
    deptName: '研发部门',
    email: 'aoteman@126.com',
    mobile: '18818260277',
    sex: 1,
    status: 0,
    loginIp: '127.0.0.1',
    loginDate: [2026, 12, 14, 23, 59, 58],
  },
  { id: 9007199254740993n, username: 'big', nickname: '大编号', sex: 9, status: 1 },
];

/** 日期契约样例，与 JavaExcel#dateRows 相同：固定的边界时刻，加 200 个 1900-03-01 至 2100-01-01 之间按固定步长取的秒级时刻。 */
export const DATE_ROWS = (() => {
  const dates = [
    [1000, 1, 1, 0, 0, 0],
    [1899, 12, 30, 12, 0, 0],
    [1899, 12, 31, 23, 59, 59],
    [1900, 1, 1, 0, 0, 0],
    [1900, 2, 28, 23, 59, 59],
    [1900, 3, 1, 0, 0, 0],
    [1904, 1, 1, 0, 0, 0],
    [1970, 1, 1, 0, 0, 0],
    [1988, 4, 10, 2, 30, 0],
    [2000, 2, 29, 12, 30, 45],
    [2026, 12, 14, 23, 59, 58],
    [2038, 1, 19, 3, 14, 8],
    [9999, 12, 31, 23, 59, 59],
  ];
  const base = Date.UTC(1900, 2, 1) / 1000;
  const range = Date.UTC(2100, 0, 1) / 1000 - base;
  for (let i = 1; i <= 200; i++) {
    const t = new Date((base + ((i * 2654435761) % range)) * 1000);
    dates.push([t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate(), t.getUTCHours(), t.getUTCMinutes(), t.getUTCSeconds()]);
  }
  return dates.map((loginDate, i) => ({ id: BigInt(i + 1), username: `d${i + 1}`, sex: 1, status: 0, loginDate }));
})();
