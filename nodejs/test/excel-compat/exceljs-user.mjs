// 用 ExcelJS 4.4.0 复现 Java 基线 ExcelUtils 的用户导入读取与模板、导出写入（选型兼容性测试用，不是 src/ 的实现）。
// 读取：按表头文字（去首尾空白）匹配列、读全部工作表、跳过全空行、文本去首尾空白（Fesod autoTrim），字典按标签取值、
// 取不到为 null；Long 列按十进制整数解析。写入：表头宋体 14 号加粗、25% 灰（indexed 22）、居中换行、细边框；Long 写文本，
// Integer 写数值，LocalDateTime 写 yyyy-MM-dd HH:mm:ss 的日期序列值，null 写空单元格，字典值找不到写空串；
// 列宽为最长 UTF-8 字节数加 2，上限 255。
import ExcelJS from 'exceljs';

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

function emptyToNull(text) {
  if (text === null) {
    return null;
  }
  const trimmed = text.trim();
  return trimmed === '' ? null : trimmed;
}

export class ExcelReadError extends Error {}

function convert(field, value) {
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
    if (typeof value === 'number') {
      return Math.trunc(value);
    }
    if (!/^[+-]?\d+$/.test(text)) {
      throw new ExcelReadError(`第 ${field.head} 列不是整数：${text}`);
    }
    return Number(text);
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
        item[field.key] = col === undefined ? null : convert(field, row.getCell(col).value);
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
    // value 为 [年, 月, 日, 时, 分, 秒] 的本地时间。直接写序列值，算法同 POI DateUtil.getExcelDate（整天数 + 当天毫秒 / 86400000），
    // 与 Java 逐位相同；传 Date 时 ExcelJS 用 毫秒 / 86400000 + 25569，末位会差（显示相同）
    const [y, mo, d, h, mi, s] = value;
    const iso = `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}T${String(h).padStart(2, '0')}:${String(mi).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    const days = (Date.UTC(y, mo - 1, d) - Date.UTC(1899, 11, 30)) / 86_400_000;
    const fraction = (((h * 60.0 + mi) * 60.0 + s) * 1000.0) / 86_400_000;
    return { value: fraction + days, numFmt: 'yyyy-MM-dd HH:mm:ss', width: utf8Length(iso) };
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
