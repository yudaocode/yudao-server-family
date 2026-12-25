import { describe, expect, it } from 'vitest';

import { SystemError } from '../common/exception/service-exception.js';
import type { DictDataItem, DictDataSource } from '../dict/dict-data-source.js';
import { DictFrameworkUtils } from '../dict/dict-framework-utils.js';
import { buildZip, type FixtureCell, minimalXlsx, sheetRowsXml, zipEntry } from '../../../test/excel/xlsx-fixtures.js';
import { longColumn, stringColumn } from './excel-column.js';
import { ExcelReadError, javaLongValue, readExcel, type ReadField } from './excel-reader.js';
import { writeExcel } from './excel-writer.js';
import { MAX_ENTRIES, ZipGuardError, checkZip } from './zip-guard.js';

const DICTS: Record<string, readonly DictDataItem[]> = {
  system_user_sex: [
    { value: '1', label: '男' },
    { value: '2', label: '女' },
  ],
  common_status: [
    { value: '0', label: '开启' },
    { value: '1', label: '关闭' },
  ],
  broken: [{ value: 'x', label: '坏值' }],
};

const source: DictDataSource = { getDictDataList: (type) => Promise.resolve(DICTS[type] ?? []) };
const dicts = (): ReturnType<DictFrameworkUtils['session']> => new DictFrameworkUtils(source).session();

/** UserImportExcelVO 的读取字段（同 `system/user/user.excel.ts`）。 */
const FIELDS = [
  { key: 'username', head: '登录名称', type: 'string' },
  { key: 'nickname', head: '用户名称', type: 'string' },
  { key: 'deptId', head: '部门编号', type: 'long' },
  { key: 'email', head: '用户邮箱', type: 'string' },
  { key: 'mobile', head: '手机号码', type: 'string' },
  { key: 'sex', head: '用户性别', type: 'dictInteger', dictType: 'system_user_sex' },
  { key: 'status', head: '账号状态', type: 'dictInteger', dictType: 'common_status' },
] as const satisfies readonly ReadField[];

const HEAD = ['登录名称', '用户名称', '部门编号', '用户邮箱', '手机号码', '用户性别', '账号状态'];

function book(rows: ReadonlyArray<readonly FixtureCell[]>, head: readonly FixtureCell[] = HEAD): Buffer {
  return minimalXlsx([{ name: 'Sheet1', data: sheetRowsXml([head, ...rows]) }]);
}

describe('readExcel 表头与行', () => {
  it('按表头文字匹配列：与列序无关，多余列忽略，缺少的列为 null，重名取第一列', async () => {
    const content = minimalXlsx([
      {
        name: 'Sheet1',
        data: sheetRowsXml([
          ['账号状态', '多余', '登录名称', '用户名称', '登录名称'],
          ['关闭', 'x', 'first', '昵称', 'second'],
        ]),
      },
    ]);
    const rows = await readExcel(content, FIELDS, dicts());
    expect(rows).toEqual([{ username: 'first', nickname: '昵称', deptId: null, email: null, mobile: null, sex: null, status: 1 }]);
  });

  it('表头首尾只去不大于 U+0020 的字符：空格、制表符匹配，全角空格、不换行空格不匹配', async () => {
    const trimmed = await readExcel(book([['a1234', '昵称']], [' \t登录名称 \n', '用户名称']), FIELDS, dicts());
    expect(trimmed[0]).toMatchObject({ username: 'a1234', nickname: '昵称' });
    const fullWidth = await readExcel(book([['a1234', '昵称']], ['\u3000登录名称', '用户名称\u00a0']), FIELDS, dicts());
    expect(fullWidth[0]).toMatchObject({ username: null, nickname: null });
  });

  it('文本首尾去掉不大于 U+0020 的字符，去完为空按空单元格；全角空格、不换行空格保留', async () => {
    const rows = await readExcel(book([[' \t abc \r\n', '\u3000昵称\u00a0', null, '   ', '', null, null]]), FIELDS, dicts());
    expect(rows).toEqual([{ username: 'abc', nickname: '\u3000昵称\u00a0', deptId: null, email: null, mobile: null, sex: null, status: null }]);
  });

  it('只有空白字符的行与没有单元格的行是空行，跳过', async () => {
    const rows = await readExcel(book([['  ', ' ', null], [null], ['x1234', null], ['\u3000']]), FIELDS, dicts());
    expect(rows.map((row) => row.username)).toEqual(['x1234', '\u3000']);
  });

  it('读全部工作表（含隐藏的），每个工作表有自己的表头', async () => {
    const content = minimalXlsx([
      { name: '甲', data: sheetRowsXml([HEAD, ['a1234', '一']]) },
      { name: '乙', hidden: true, data: sheetRowsXml([['用户名称', '登录名称'], ['二', 'b1234']]) },
      { name: '丙', data: sheetRowsXml([HEAD]) },
    ]);
    const rows = await readExcel(content, FIELDS, dicts());
    expect(rows.map((row) => [row.username, row.nickname])).toEqual([
      ['a1234', '一'],
      ['b1234', '二'],
    ]);
  });

  it('空文件返回空列表；只有表头返回空列表', async () => {
    expect(await readExcel(Buffer.alloc(0), FIELDS, dicts())).toEqual([]);
    expect(await readExcel(book([]), FIELDS, dicts())).toEqual([]);
  });

  it('数值单元格读进文本列：整数不带小数点和指数', async () => {
    const rows = await readExcel(book([['a1234', null, null, null, { num: '15601691300' }, null, null]]), FIELDS, dicts());
    expect(rows[0]?.mobile).toBe('15601691300');
  });
});

describe('readExcel Long 列', () => {
  const deptIds = async (cells: FixtureCell[]): Promise<Array<bigint | null>> => {
    const rows = await readExcel(book(cells.map((cell) => ['a1234', null, cell])), FIELDS, dicts());
    return rows.map((row) => row.deptId);
  };

  it('文本单元格按原文读成 bigint（同 new BigDecimal(文本).longValue()）', async () => {
    expect(
      await deptIds([
        '9007199254740993',
        '-9007199254740993',
        '+0012',
        '１２３',
        '1.9',
        '-1.9',
        '1e2',
        '12E-1',
        '9223372036854775807',
        '9223372036854775808',
        '18446744073709551617',
        '1e64',
      ]),
    ).toEqual([9007199254740993n, -9007199254740993n, 12n, 123n, 1n, -1n, 100n, 1n, 9223372036854775807n, -9223372036854775808n, 1n, 0n]);
  });

  it('空白与空单元格为 null', async () => {
    expect(await deptIds(['  ', null])).toEqual([null, null]);
  });

  it('数值单元格取 <v> 原文按 15 位有效数字、HALF_UP 舍入再取整', async () => {
    expect(
      await deptIds([{ num: '1' }, { num: '9007199254740991' }, { num: '9123456789012345' }, { num: '31234567890123446' }, { num: '-9123456789012345' }, { num: '1.5E3' }, { num: '12.9' }]),
    ).toEqual([1n, 9007199254740990n, 9123456789012350n, 31234567890123400n, -9123456789012350n, 1500n, 12n]);
  });

  it('布尔读成 1、0', async () => {
    expect(await deptIds([{ bool: true }, { bool: false }])).toEqual([1n, 0n]);
  });

  it('无法转换时整体失败，错误带行列下标（行含表头，从 0 起）', async () => {
    const error = await readExcel(book([['a1234', null, '10'], ['b1234', null, '1x']]), FIELDS, dicts()).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ExcelReadError);
    expect(error).toBeInstanceOf(SystemError);
    expect(error).toMatchObject({ rowIndex: 2, columnIndex: 2 });
    for (const bad of ['1,000', '1 2', '0x10', 'NaN', '1e', '.', '１２３\u3000']) {
      await expect(readExcel(book([['a1234', null, bad]]), FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
    }
  });

  it('javaLongValue：超出 Long 取低 64 位，指数很大时为 0', () => {
    expect(javaLongValue('9223372036854775808')).toBe(-9223372036854775808n);
    expect(javaLongValue('1e-3')).toBe(0n);
    expect(javaLongValue('-0.9')).toBe(0n);
    expect(() => javaLongValue('1e99999999999')).toThrow();
    // 指数本身与标度都要在 int 范围内（JDK 17 实跑）
    expect(javaLongValue('1e02147483647')).toBe(0n);
    expect(javaLongValue('1e-2147483647')).toBe(0n);
    for (const bad of ['1e2147483648', '1.0e2147483648', '0e2147483648', '1e-2147483648']) {
      expect(() => javaLongValue(bad), bad).toThrow();
    }
  });
});

describe('readExcel 字典列', () => {
  it('按标签反查值再转成 Integer，反查不到为 null', async () => {
    const rows = await readExcel(book([['a1234', null, null, null, null, '女', '关闭'], ['b1234', null, null, null, null, '未知', ' 开启 '], ['c1234', null, null, null, null, '女 ', '']]), FIELDS, dicts());
    expect(rows.map((row) => [row.sex, row.status])).toEqual([
      [2, 1],
      [null, 0],
      [2, null],
    ]);
  });

  it('只认文本单元格：数值、布尔单元格为 null', async () => {
    const rows = await readExcel(book([['a1234', null, null, null, null, { num: '1' }, { bool: true }]]), FIELDS, dicts());
    expect(rows[0]).toMatchObject({ sex: null, status: null });
  });

  it('字典的值不是整数时整体失败（hutool 转换异常）', async () => {
    const fields = [{ key: 'v', head: 'V', type: 'dictInteger', dictType: 'broken' }] as const satisfies readonly ReadField[];
    await expect(readExcel(minimalXlsx([{ name: 'S', data: sheetRowsXml([['V'], ['坏值']]) }]), fields, dicts())).rejects.toBeInstanceOf(ExcelReadError);
  });
});

describe('readExcel CSV', () => {
  const COLUMNS = [
    { key: 'a', head: 'a', type: 'string' },
    { key: 'b', head: 'b', type: 'string' },
    { key: 'n', head: 'n', type: 'long' },
  ] as const satisfies readonly ReadField[];

  const read = async (content: string | Buffer): Promise<unknown[][]> =>
    (await readExcel(Buffer.from(content as string), COLUMNS, dicts())).map((row) => [row.a, row.b, row.n]);

  // 期望值为固定 Java 9be291b8 的 ExcelUtils.read 在 JDK 17、UTF-8 下的实跑结果
  it.each<[string, unknown[][]]>([
    // 类型识别与表头
    ['not an excel file', []],
    ['PK\x05\x06' + '\0'.repeat(18), []],
    ['a,b,n\r\n', []],
    ['a,b,n\r\n名,x,1\r\n', [['名', 'x', 1n]]],
    ['\ufeffa,b,n\nx', [['x', null, null]]],
    ['x\ny', [[null, null, null]]],
    [' a , b \n1,2', [['1', '2', null]]],
    ['b,a\n1,2', [['2', '1', null]]],
    ['a,a\n1,2', [['1', null, null]]],
    ['a,b,n\n1', [['1', null, null]]],
    // 空行不算记录，只有空单元格的记录算一行
    ['a,b,n\n\r\n,,\n', [[null, null, null]]],
    ['a,b\n,\n,,\n \n', Array.from({ length: 3 }, () => [null, null, null])],
    ['a,b\na\n\n\r\na', [['a', null, null], ['a', null, null]]],
    // 双引号
    ['a,b\n""', [[null, null, null]]],
    ['a,b\n","', [[',', null, null]]],
    ['a,b\na"a', [['a"a', null, null]]],
    ['a,b\n"a" ,a', [['a', 'a', null]]],
    ['a,b,n\n"x ""y"", z\nw" ,b"c," 7 "', [['x "y", z\nw', 'b"c', 7n]]],
    ['a,b\na\n"a', [['a', null, null]]],
    ['a,b,n\nx,,\n"y,1', [['x', null, null]]],
    // 全角空格为空单元格，只有 NUL 时去首尾后是空串
    ['a,b,n\n\u3000,\0,', [[null, '', null]]],
  ])('%j', async (content, want) => {
    expect(await read(content)).toEqual(want);
  });

  it.each([
    [' 5 ', 5n],
    ['-1.9', -1n],
    ['1E+2', 100n],
    ['１２', 12n],
    ['.5', 0n],
    ['9223372036854775808', -9223372036854775808n],
  ])('Long 列 %j', async (text, want) => {
    expect(await read(`a,b,n\n,,${text}`)).toEqual([[null, null, want]]);
  });

  it.each(['a,b\n"a"a', 'a,b,n\n"x"y', 'a,b,n\n,,z', 'a,b,n\n,,\0', 'a,b,n\n,,1e99999999999', 'a,b,n\n,,0x10', 'a,b,n\n,,1 2', 'a,b,n\n,,.'])(
    '%j 整体失败',
    async (content) => {
      await expect(read(content)).rejects.toBeInstanceOf(SystemError);
    },
  );

  it('转换失败带行列下标', async () => {
    await expect(read('a,b,n\nx\n,,z')).rejects.toMatchObject({ rowIndex: 2, columnIndex: 2 });
  });

  it('字典列按标签反查，反查不到为 null', async () => {
    const content = Buffer.from('账号状态,登录名称,用户性别\r\n 关闭 ,a1234,"女"\r\n1,b1234,\0\r\n');
    const rows = await readExcel(content, FIELDS, dicts());
    expect(rows.map((row) => [row.username, row.sex, row.status])).toEqual([
      ['a1234', 2, 1],
      ['b1234', null, null],
    ]);
  });
});

describe('readExcel 损坏与上限', () => {
  it('任何一个工作表损坏都整体失败，第一个工作表的合法行也不返回（Java SAX 解析先失败）', async () => {
    const broken = '<row r="1"><c r="A1" t="inlineStr"><is><t>登录名称</t></is></c></c>';
    const content = minimalXlsx([
      { name: '好表', data: sheetRowsXml([HEAD, ['a1234', '原子性']]) },
      { name: '坏表', data: broken },
    ]);
    await expect(readExcel(content, FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
  });

  it('截断的 zip 报错，只有文件头的也不按 CSV 读', async () => {
    await expect(readExcel(Buffer.from('PK\x03\x04'), FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
    const content = book([['a1234']]);
    await expect(readExcel(content.subarray(0, content.length - 30), FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
  });

  it('OLE2 文件头（Excel 97-2003 BIFF、加密文件）明确拒绝并提示另存为 xlsx', async () => {
    const ole2 = Buffer.concat([Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]), Buffer.alloc(504)]);
    const error = await readExcel(ole2, FIELDS, dicts()).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ExcelReadError);
    expect((error as Error).message).toContain('xlsx');
  });

  it('压缩比超过 100 倍的条目拒绝（炸弹）', async () => {
    const bomb = buildZip([{ name: 'xl/bomb.bin', data: Buffer.alloc(4 * 1024 * 1024) }]);
    await expect(checkZip(bomb)).rejects.toBeInstanceOf(ZipGuardError);
    // 小于 100 KB 的条目不检查压缩比
    await expect(checkZip(buildZip([{ name: 'a.bin', data: Buffer.alloc(90 * 1024) }]))).resolves.toHaveLength(1);
    // 放进正常工作簿里同样整体失败
    const normal = minimalXlsx([{ name: 'S', data: sheetRowsXml([HEAD, ['a1234']]) }]);
    const withBomb = buildZip([
      ...entriesOf(normal),
      { name: 'xl/media/bomb.bin', data: Buffer.alloc(4 * 1024 * 1024) },
    ]);
    await expect(readExcel(withBomb, FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
  });

  it('条目数超过 1000 拒绝', async () => {
    const parts = Array.from({ length: MAX_ENTRIES + 1 }, (_, i) => ({ name: `f${i}.txt`, data: 'x', method: 'store' as const }));
    await expect(checkZip(buildZip(parts))).rejects.toThrow(/条目数/);
    await expect(checkZip(buildZip(parts.slice(0, MAX_ENTRIES)))).resolves.toHaveLength(MAX_ENTRIES);
  });
});

function entriesOf(zip: Buffer): Array<{ name: string; data: string }> {
  const names = ['[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', 'xl/worksheets/sheet1.xml'];
  return names.map((name) => ({ name, data: zipEntry(zip, name) as string }));
}

describe('写出再读回', () => {
  it('Long、文本经 writeExcel 写出后读回相同：超出 2^53 的编号、控制字符与 _xHHHH_ 原文都不变', async () => {
    interface Row {
      id: bigint;
      text: string;
    }
    const sheet = {
      sheetName: '数据',
      columns: [longColumn('编号', (row: Row) => row.id), stringColumn('文本', (row: Row) => row.text)],
    };
    const text = 'a\u0001b_x0041_c\t尾';
    const buffer = await writeExcel(sheet, [{ id: 9007199254740993n, text }], { dicts: dicts(), clock: { format: () => '' } });
    const fields = [
      { key: 'id', head: '编号', type: 'long' },
      { key: 'text', head: '文本', type: 'string' },
    ] as const satisfies readonly ReadField[];
    expect(await readExcel(buffer, fields, dicts())).toEqual([{ id: 9007199254740993n, text }]);
  });
});

it.each(['#N/A', '#DIV/0!'])('Excel 错误值 %s：字符串保留原文，Long 转换拒绝整份文件', async (error) => {
  const cell = { raw: ` t="e"><v>${error}</v></c>` };
  const [row] = await readExcel(book([[cell]]), FIELDS, dicts());
  expect(row?.username).toBe(error);
  await expect(readExcel(book([['first'], ['second', null, cell]]), FIELDS, dicts())).rejects.toBeInstanceOf(ExcelReadError);
});
