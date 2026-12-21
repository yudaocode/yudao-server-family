/**
 * Excel 导出（Java `ExcelUtils#write`，Apache Fesod + POI）：用 ExcelJS 4.4.0 生成 XLSX，文件名沿用 Java 的 `.xls`。
 *
 * - 一个工作表、一行表头；表头样式同 Fesod DefaultStyle：宋体 14 号加粗、25% 灰（POI 索引色 22）实心填充、居中换行、细边框；
 * - 单元格类型见 `excel-column.ts`；日期是序列值（POI `DateUtil.getExcelDate`）加日期格式；
 * - 列宽同 `ColumnWidthMatchStyleStrategy`：表头与各单元格的 UTF-8 字节数加 2 取最大，上限 255；数值按 `toString`、日期按
 *   `LocalDateTime#toString` 计长度；
 * - 响应头 `Content-Type: application/vnd.ms-excel;charset=UTF-8`、`Content-Disposition: attachment;filename=` 加
 *   `URLEncoder.encode(filename, UTF-8)`；整个文件在内存里生成后返回，生成失败时抛异常（Java 在写完之后才设置响应头，
 *   失败时同样是统一的 JSON 错误响应）。
 *
 * 与 Java 的差异（默认值照 E2E 与 Go、Rust 的输出，`poiExactCells` 为真时同 POI）：
 * - 空单元格：POI 为 null 字段写带样式的空 `<c>`，默认不写出；
 * - 日期格式串：POI 写 `yyyy-MM-dd HH:mm:ss`，默认写 Excel 规范化的 `yyyy\-mm\-dd\ hh:mm:ss`，显示相同，共用 E2E 按它识别日期。
 */
import ExcelJS from 'exceljs';

import { SystemError } from '../common/exception/service-exception.js';
import type { ExcelCell, ExcelColumn, ExcelSheetDef, ExcelWriteContext } from './excel-column.js';
import { javaLocalDateTimeToString, poiExcelSerial } from './local-date-time.js';

/** `ExcelUtils#write` 设置的响应内容类型。 */
export const EXCEL_CONTENT_TYPE = 'application/vnd.ms-excel;charset=UTF-8';

/** ColumnWidthMatchStyleStrategy.MAX_COLUMN_WIDTH。 */
const MAX_COLUMN_WIDTH = 255;

/** POI SpreadsheetVersion.EXCEL2007#getMaxTextLength：文本单元格超过时 POI 抛 IllegalArgumentException。 */
const MAX_CELL_TEXT_LENGTH = 32_767;

const DATE_FORMAT_CANONICAL = 'yyyy\\-mm\\-dd\\ hh:mm:ss';
const DATE_FORMAT_POI = 'yyyy-MM-dd HH:mm:ss';

export interface ExcelWriteOptions {
  /** 为真时空单元格写成带默认字体的空 `<c>`、日期格式串同 POI（默认假）。 */
  readonly poiExactCells?: boolean;
}

/** 导出的响应：头与内容，由控制器写出。 */
export interface ExcelDownload {
  readonly headers: {
    readonly 'Content-Type': string;
    readonly 'Content-Disposition': string;
  };
  readonly body: Buffer;
}

/** `java.net.URLEncoder#encode(text, UTF_8)`：空格为 `+`，只保留字母数字与 `.-*_`，未成对的代理项按 `?` 编码。 */
export function javaUrlEncode(text: string): string {
  const wellFormed = text.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '?');
  return encodeURIComponent(wellFormed)
    .replace(/[!'()~]/g, (char) => `%${char.charCodeAt(0).toString(16).toUpperCase()}`)
    .replaceAll('%20', '+');
}

/** `HttpUtils.encodeUtf8` 后的 Content-Disposition 值。 */
export function contentDisposition(filename: string): string {
  return `attachment;filename=${javaUrlEncode(filename)}`;
}

function isEscapeAt(text: string, index: number): boolean {
  return /^_x[0-9A-Fa-f]{4}_/.test(text.slice(index, index + 7));
}

/**
 * 文本写进 XLSX 前的转义（POI `XSSFRichTextString#utfEncode`）：XML 1.0 不允许的控制字符写成 `_xHHHH_`，文本里原有的
 * `_xHHHH_` 写成 `_x005F_xHHHH_`；ExcelJS 读取时还原。ExcelJS 自己会丢掉控制字符，所以必须先转义。
 */
export function escapeOoxmlText(text: string): string {
  let out = '';
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    const char = text[i] as string;
    if (char === '_' && isEscapeAt(text, i)) {
      out += '_x005F_';
    } else if (char === '\t' || char === '\n' || char === '\r') {
      out += char;
    } else if (code < 0x20 || code === 0xfffe || code === 0xffff) {
      out += `_x${code.toString(16).toUpperCase().padStart(4, '0')}_`;
    } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length && text.charCodeAt(i + 1) >= 0xdc00 && text.charCodeAt(i + 1) <= 0xdfff) {
      out += char + (text[i + 1] as string);
      i++;
    } else if (code >= 0xd800 && code <= 0xdfff) {
      // 未成对的代理项：UTF-8 编码时 Java 写 `?`
      out += '?';
    } else {
      out += char;
    }
  }
  return out;
}

function utf8Length(text: string): number {
  return Buffer.byteLength(text, 'utf8');
}

/** 单元格参与列宽计算的 UTF-8 字节数；空单元格不参与（返回 -1）。 */
function cellWidth(cell: ExcelCell): number {
  switch (cell.kind) {
    case 'text':
      return utf8Length(cell.text);
    case 'number':
    case 'boolean':
      return utf8Length(String(cell.value));
    case 'date':
    case 'time':
    case 'datetime':
      return utf8Length(javaLocalDateTimeToString(cell.value));
    default:
      return -1;
  }
}

const HEAD_STYLE = {
  font: { name: '宋体', size: 14, bold: true },
  fill: { type: 'pattern', pattern: 'solid', fgColor: { indexed: 22 } },
  alignment: { horizontal: 'center', vertical: 'middle', wrapText: true },
  border: { top: { style: 'thin' }, bottom: { style: 'thin' }, left: { style: 'thin' }, right: { style: 'thin' } },
} as const;

function checkedText(text: string, ref: string): string {
  if (text.length > MAX_CELL_TEXT_LENGTH) {
    throw new SystemError(`Excel 单元格 ${ref} 的文本超过 ${MAX_CELL_TEXT_LENGTH} 个字符`);
  }
  return escapeOoxmlText(text);
}

/** 生成 XLSX 文件的字节。 */
export async function writeExcel<T>(
  sheet: Pick<ExcelSheetDef<T>, 'sheetName' | 'columns'>,
  rows: readonly T[],
  context: ExcelWriteContext,
  options: ExcelWriteOptions = {},
): Promise<Buffer> {
  const columns: readonly ExcelColumn<T>[] = sheet.columns;
  const workbook = new ExcelJS.Workbook();
  const worksheet = workbook.addWorksheet(sheet.sheetName);
  const widths: number[] = [];
  const headRow = worksheet.getRow(1);
  columns.forEach((column, index) => {
    const cell = headRow.getCell(index + 1);
    cell.value = checkedText(column.head, `${index + 1}:1`);
    Object.assign(cell, structuredClone(HEAD_STYLE));
    widths[index] = Math.min(utf8Length(column.head) + 2, MAX_COLUMN_WIDTH);
  });
  const dateFormat = options.poiExactCells === true ? DATE_FORMAT_POI : DATE_FORMAT_CANONICAL;
  for (let r = 0; r < rows.length; r++) {
    const row = rows[r] as T;
    const excelRow = worksheet.getRow(r + 2);
    for (let c = 0; c < columns.length; c++) {
      const cellDef = await (columns[c] as ExcelColumn<T>).cell(row, context);
      const cell = excelRow.getCell(c + 1);
      switch (cellDef.kind) {
        case 'text':
          cell.value = checkedText(cellDef.text, `${c + 1}:${r + 2}`);
          break;
        case 'number':
        case 'boolean':
          cell.value = cellDef.value;
          break;
        case 'date':
        case 'time':
        case 'datetime':
          cell.value = poiExcelSerial(cellDef.value);
          cell.numFmt = cellDef.kind === 'date' ? 'yyyy-MM-dd' : cellDef.kind === 'time' ? 'HH:mm:ss' : dateFormat;
          break;
        default:
          if (options.poiExactCells === true) {
            // ExcelJS 只输出带样式的空单元格，给正文默认字体
            cell.font = { name: 'Calibri', size: 11 };
          }
          break;
      }
      const width = cellWidth(cellDef);
      if (width >= 0) {
        widths[c] = Math.max(widths[c] as number, Math.min(width + 2, MAX_COLUMN_WIDTH));
      }
    }
  }
  widths.forEach((width, index) => {
    worksheet.getColumn(index + 1).width = width;
  });
  return Buffer.from(await workbook.xlsx.writeBuffer());
}

/** `ExcelUtils#write`：生成文件，返回响应头与内容。 */
export async function exportExcel<T>(
  sheet: ExcelSheetDef<T>,
  rows: readonly T[],
  context: ExcelWriteContext,
  options: ExcelWriteOptions = {},
): Promise<ExcelDownload> {
  const body = await writeExcel(sheet, rows, context, options);
  return {
    headers: { 'Content-Type': EXCEL_CONTENT_TYPE, 'Content-Disposition': contentDisposition(sheet.fileName) },
    body,
  };
}
