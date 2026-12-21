import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import { LocalDate } from '../common/util/date/local-date.js';
import { SystemError } from '../common/exception/service-exception.js';
import type { DictDataItem, DictDataSource } from '../dict/dict-data-source.js';
import { DictFrameworkUtils } from '../dict/dict-framework-utils.js';
import { zipEntry } from '../../../test/excel/xlsx-fixtures.js';
import {
  booleanColumn,
  dateColumn,
  dateTimeColumn,
  dictColumn,
  type ExcelSheetDef,
  type ExcelWriteContext,
  integerColumn,
  longColumn,
  multiDictColumn,
  stringColumn,
  timeColumn,
} from './excel-column.js';
import { exportExcel, escapeOoxmlText, EXCEL_CONTENT_TYPE, javaUrlEncode, writeExcel } from './excel-writer.js';
import { javaLocalDateTimeToString, parseWallTime, poiExcelSerial } from './local-date-time.js';

const DICTS: Record<string, readonly DictDataItem[]> = {
  system_user_sex: [
    { value: '1', label: '男' },
    { value: '2', label: '女' },
  ],
  common_status: [
    { value: '0', label: '开启' },
    { value: '1', label: '关闭' },
  ],
};

const source: DictDataSource = { getDictDataList: (type) => Promise.resolve(DICTS[type] ?? []) };

/** 服务端时区的墙上时间：直接按 UTC 当作墙上时间，换算本身由 ZoneClock 的单测覆盖。 */
const clock = { format: (date: Date) => date.toISOString().replace('T', ' ').replace('Z', '') };

function context(): ExcelWriteContext {
  return { dicts: new DictFrameworkUtils(source).session(), clock };
}

interface UserRow {
  id: bigint;
  username: string;
  nickname: string;
  deptName: string | null;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  status: number;
  loginIp: string | null;
  loginDate: Date | null;
}

/** UserRespVO 导出的列，同 `system/user/user.excel.ts`（这里只测框架，不引用 system）。 */
const USER_SHEET: ExcelSheetDef<UserRow> = {
  fileName: '用户数据.xls',
  sheetName: '数据',
  columns: [
    longColumn('用户编号', (row) => row.id),
    stringColumn('用户名称', (row) => row.username),
    stringColumn('用户昵称', (row) => row.nickname),
    stringColumn('部门名称', (row) => row.deptName),
    stringColumn('用户邮箱', (row) => row.email),
    stringColumn('手机号码', (row) => row.mobile),
    dictColumn('用户性别', 'system_user_sex', (row) => row.sex),
    dictColumn('帐号状态', 'common_status', (row) => row.status),
    stringColumn('最后登录IP', (row) => row.loginIp),
    dateTimeColumn('最后登录时间', (row) => row.loginDate),
  ],
};

/** 与 nodejs/test/excel-compat 的 EXPORT_ROWS 相同的两行：Java 写出的同一份文件的列宽 18、14、14、14、17、14、14、14、16、21。 */
const ROWS: UserRow[] = [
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
    loginDate: new Date('2026-12-14T23:59:58.000Z'),
  },
  { id: 9007199254740993n, username: 'big', nickname: '大编号', deptName: null, email: null, mobile: null, sex: 9, status: 1, loginIp: null, loginDate: null },
];

async function load(buffer: Buffer): Promise<ExcelJS.Workbook> {
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(buffer as unknown as Parameters<typeof workbook.xlsx.load>[0]);
  return workbook;
}

describe('writeExcel 单元格', () => {
  it('Long 写文本（超出 2^53 不丢精度）、Integer 写数值、日期写序列值与日期格式、字典写标签', async () => {
    const buffer = await writeExcel(USER_SHEET, ROWS, context());
    const sheet = (await load(buffer)).getWorksheet('数据');
    expect(sheet).toBeDefined();
    expect(sheet?.getRow(1).values).toEqual([undefined, '用户编号', '用户名称', '用户昵称', '部门名称', '用户邮箱', '手机号码', '用户性别', '帐号状态', '最后登录IP', '最后登录时间']);
    const first = sheet?.getRow(2);
    expect(first?.getCell(1).value).toBe('1');
    expect(first?.getCell(1).type).toBe(ExcelJS.ValueType.String);
    expect(first?.getCell(7).value).toBe('男');
    expect(first?.getCell(8).value).toBe('开启');
    // 序列值在 XML 里是 46370.999976851854（Java 写出的同一行，见 test/excel-compat/out 的 java-export.xlsx）
    expect(zipEntry(buffer, 'xl/worksheets/sheet1.xml')).toContain('<v>46370.999976851854</v>');
    const second = sheet?.getRow(3);
    expect(second?.getCell(1).value).toBe('9007199254740993');
    expect(second?.getCell(7).value).toBe('');
    expect(second?.getCell(8).value).toBe('关闭');
  });

  it('Integer 是数值单元格，null 不写单元格（字典列为 null 也不写，找不到标签写空串）', async () => {
    interface Row {
      count: number | null;
      sex: number | null;
      name: string | null;
    }
    const sheet: ExcelSheetDef<Row> = {
      fileName: 'x.xls',
      sheetName: '数据',
      columns: [
        integerColumn('数量', (row) => row.count),
        dictColumn('性别', 'system_user_sex', (row) => row.sex),
        stringColumn('名称', (row) => row.name),
      ],
    };
    const buffer = await writeExcel(
      sheet,
      [
        { count: 12, sex: null, name: null },
        { count: null, sex: 9, name: '' },
      ],
      context(),
    );
    const xml = zipEntry(buffer, 'xl/worksheets/sheet1.xml') as string;
    expect(xml).toContain('<c r="A2"><v>12</v></c>');
    expect(xml).not.toContain('r="B2"');
    expect(xml).not.toContain('r="C2"');
    expect(xml).not.toContain('r="A3"');
    expect(xml).toContain('r="B3" t="s"');
    expect(xml).toContain('r="C3" t="s"');
    const rows = (await load(buffer)).getWorksheet('数据');
    expect(rows?.getRow(2).getCell(1).type).toBe(ExcelJS.ValueType.Number);
    expect(rows?.getRow(3).getCell(2).value).toBe('');
    expect(rows?.getRow(3).getCell(3).value).toBe('');
  });

  it('日期格式串默认是 Excel 规范化的 yyyy\\-mm\\-dd\\ hh:mm:ss；poiExactCells 为真时同 POI', async () => {
    const styles = (buffer: Buffer): string => zipEntry(buffer, 'xl/styles.xml') as string;
    expect(styles(await writeExcel(USER_SHEET, ROWS, context()))).toContain('formatCode="yyyy\\-mm\\-dd\\ hh:mm:ss"');
    const exact = await writeExcel(USER_SHEET, ROWS, context(), { poiExactCells: true });
    expect(styles(exact)).toContain('formatCode="yyyy-MM-dd HH:mm:ss"');
    // POI 为 null 字段写带样式的空单元格
    expect(zipEntry(exact, 'xl/worksheets/sheet1.xml')).toMatch(/<c r="D3" s="\d+"\/>/);
  });

  it('表头样式：宋体 14 号加粗、25% 灰填充、居中换行、细边框', async () => {
    const sheet = (await load(await writeExcel(USER_SHEET, [], context()))).getWorksheet('数据');
    const head = sheet?.getRow(1).getCell(1);
    expect(head?.font).toMatchObject({ name: '宋体', size: 14, bold: true });
    expect(head?.fill).toMatchObject({ type: 'pattern', pattern: 'solid', fgColor: { indexed: 22 } });
    expect(head?.alignment).toMatchObject({ horizontal: 'center', vertical: 'middle', wrapText: true });
    expect(head?.border).toMatchObject({ top: { style: 'thin' }, bottom: { style: 'thin' }, left: { style: 'thin' }, right: { style: 'thin' } });
  });

  it('没有数据时只有表头', async () => {
    const sheet = (await load(await writeExcel(USER_SHEET, [], context()))).getWorksheet('数据');
    expect(sheet?.rowCount).toBe(1);
  });

  it('文本超过 32767 个字符时按系统异常（POI 同样抛异常）', async () => {
    const sheet: ExcelSheetDef<{ text: string }> = { fileName: 'x.xls', sheetName: '数据', columns: [stringColumn('文本', (row) => row.text)] };
    await expect(writeExcel(sheet, [{ text: 'a'.repeat(32_768) }], context())).rejects.toBeInstanceOf(SystemError);
    await expect(writeExcel(sheet, [{ text: 'a'.repeat(32_767) }], context())).resolves.toBeInstanceOf(Buffer);
  });
});

describe('writeExcel 列宽', () => {
  it('表头与单元格的 UTF-8 字节数加 2 取最大，与 Java 写出的同一行逐列相同', async () => {
    const sheet = (await load(await writeExcel(USER_SHEET, ROWS, context()))).getWorksheet('数据');
    const widths = Array.from({ length: 10 }, (_, i) => sheet?.getColumn(i + 1).width);
    expect(widths).toEqual([18, 14, 14, 14, 17, 14, 14, 14, 16, 21]);
  });

  it('日期列宽按 LocalDateTime#toString：秒为 0 时不带秒；数值按 toString；上限 255', async () => {
    interface Row {
      at: Date | null;
      n: number;
      text: string;
    }
    const sheet: ExcelSheetDef<Row> = {
      fileName: 'x.xls',
      sheetName: '数据',
      columns: [dateTimeColumn('时', (row) => row.at), integerColumn('数', (row) => row.n), stringColumn('文', (row) => row.text)],
    };
    const noSeconds = (await load(await writeExcel(sheet, [{ at: new Date('2024-02-29T12:30:00.000Z'), n: -1234567, text: 'x'.repeat(300) }], context()))).getWorksheet('数据');
    // 2024-02-29T12:30 是 16 个字节，加 2 为 18；表头「时」3 字节加 2 为 5
    expect(noSeconds?.getColumn(1).width).toBe(18);
    // 「-1234567」8 字节加 2 为 10（ExcelJS 读回时宽度恰为 9 的列会被当作默认宽度而不返回，所以不用 9）
    expect(noSeconds?.getColumn(2).width).toBe(10);
    expect(noSeconds?.getColumn(3).width).toBe(255);
    const withSeconds = (await load(await writeExcel(sheet, [{ at: new Date('2024-02-29T12:30:01.000Z'), n: 1, text: '' }], context()))).getWorksheet('数据');
    expect(withSeconds?.getColumn(1).width).toBe(21);
  });
});

describe('日期序列值（POI 5.5.1 DateUtil.getExcelDate）', () => {
  const serial = (text: string): number => poiExcelSerial(parseWallTime(text));

  it('与 Java 写出的值逐位相同', () => {
    expect(serial('2026-12-14 23:59:58')).toBe(46370.999976851854);
    expect(serial('2024-02-29 12:34:56')).toBe(45351.52425925926);
    expect(serial('2024-01-02 03:04:05')).toBeCloseTo(45293 + (3 * 3600 + 4 * 60 + 5) / 86400, 9);
  });

  it('1900 年的边界：1899-12-31 为 0 天，1900-02-28 为 59，1900-03-01 为 61，1900 年以前为 -1', () => {
    expect(serial('1899-12-31 12:00:00')).toBe(0.5);
    expect(serial('1900-01-01 00:00:00')).toBe(1);
    expect(serial('1900-02-28 00:00:00')).toBe(59);
    expect(serial('1900-03-01 00:00:00')).toBe(61);
    expect(serial('1899-12-30 00:00:00')).toBe(-1);
    expect(serial('1000-01-01 00:00:00')).toBe(-1);
    expect(serial('1970-01-01 00:00:00')).toBe(25569);
  });

  it('LocalDateTime#toString', () => {
    expect(javaLocalDateTimeToString(parseWallTime('2024-02-29 12:30:00'))).toBe('2024-02-29T12:30');
    expect(javaLocalDateTimeToString(parseWallTime('2024-02-29 12:30:05'))).toBe('2024-02-29T12:30:05');
    expect(javaLocalDateTimeToString(parseWallTime('2024-02-29 12:30:00.500'))).toBe('2024-02-29T12:30:00.500');
    expect(javaLocalDateTimeToString(parseWallTime('2024-02-29 12:30:00.123456'))).toBe('2024-02-29T12:30:00.123456');
    expect(javaLocalDateTimeToString(parseWallTime('0999-01-01 00:00:00'))).toBe('0999-01-01T00:00');
  });
});

describe('响应头与文件名', () => {
  it('Content-Type 与 Content-Disposition（URLEncoder 编码的文件名）', async () => {
    const download = await exportExcel(USER_SHEET, ROWS, context());
    expect(download.headers['Content-Type']).toBe('application/vnd.ms-excel;charset=UTF-8');
    expect(EXCEL_CONTENT_TYPE).toBe('application/vnd.ms-excel;charset=UTF-8');
    expect(download.headers['Content-Disposition']).toBe('attachment;filename=%E7%94%A8%E6%88%B7%E6%95%B0%E6%8D%AE.xls');
    expect(download.body.subarray(0, 2).toString()).toBe('PK');
  });

  it('javaUrlEncode 同 java.net.URLEncoder#encode(UTF-8)', () => {
    expect(javaUrlEncode('登录日志.xls')).toBe('%E7%99%BB%E5%BD%95%E6%97%A5%E5%BF%97.xls');
    expect(javaUrlEncode('API 访问日志.xls')).toBe('API+%E8%AE%BF%E9%97%AE%E6%97%A5%E5%BF%97.xls');
    // 只保留字母数字与 .-*_；~ ! ' ( ) 都要编码，空格是 +
    expect(javaUrlEncode("a.b-c*d_e~f!g'h(i)j k")).toBe('a.b-c*d_e%7Ef%21g%27h%28i%29j+k');
    expect(javaUrlEncode('a/b?c=d&e#f%g+h')).toBe('a%2Fb%3Fc%3Dd%26e%23f%25g%2Bh');
    // 未成对的代理项按 ? 编码，成对的按 4 字节
    expect(javaUrlEncode('a\uD800b')).toBe('a%3Fb');
    expect(javaUrlEncode('😀')).toBe('%F0%9F%98%80');
  });
});

describe('文本转义（POI utfEncode）', () => {
  it('控制字符写成 _xHHHH_，原有的 _xHHHH_ 写成 _x005F_xHHHH_，制表、换行、回车保留', () => {
    expect(escapeOoxmlText('a\u0001b')).toBe('a_x0001_b');
    expect(escapeOoxmlText('_x0041_')).toBe('_x005F_x0041_');
    expect(escapeOoxmlText('_x00zz_ _x41_')).toBe('_x00zz_ _x41_');
    expect(escapeOoxmlText('a\tb\nc\rd')).toBe('a\tb\nc\rd');
    expect(escapeOoxmlText('\uFFFE\uFFFF')).toBe('_xFFFE__xFFFF_');
    expect(escapeOoxmlText('😀')).toBe('😀');
    expect(escapeOoxmlText('x\uDC00y')).toBe('x?y');
  });
});

it('生成物的布尔、日期、时刻及多值字典按 Java ExcelUtils 输出', async () => {
  const sheet: ExcelSheetDef<number> = {
    fileName: '示例.xls',
    sheetName: '数据',
    columns: [
      booleanColumn('开关', (row) => row === 1),
      dateColumn('日期', () => LocalDate.of(2026, 2, 3)),
      timeColumn('时刻', () => '10:20:30'),
      multiDictColumn('标签', 'common_status', (row) => [' 0', null, '', row, 0n]),
    ],
  };
  const buffer = await writeExcel(sheet, [1, 9], context());
  const xml = zipEntry(buffer, 'xl/worksheets/sheet1.xml') as string;
  expect(xml).toContain('t="b"><v>1</v>');
  expect(xml).toContain('<v>46056</v>');
  expect(xml).toContain('<v>25569.430902777778</v>');
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(buffer as unknown as Parameters<typeof workbook.xlsx.load>[0]);
  const rows = workbook.worksheets[0]!;
  expect(rows.getCell('B2').numFmt).toBe('yyyy-MM-dd');
  expect(rows.getCell('C2').numFmt).toBe('HH:mm:ss');
  expect(rows.getCell('D2').value).toBe('开启、关闭、开启');
  expect(rows.getCell('D3').value).toBe('');
});
