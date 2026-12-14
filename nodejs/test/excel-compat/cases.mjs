// 生成边界与损坏样例到 out/cases：良构的用 ExcelJS 写，损坏的在 Java 原版样例上用 jszip 改写。
// 同一批文件交给 Java 基线（JavaExcel read）与 ExcelJS 读取器，比较结果。
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import zlib from 'node:zlib';

import ExcelJS from 'exceljs';
import JSZip from 'jszip';

const OUT = new URL('./out/cases/', import.meta.url);
const SAMPLE = `${process.env.EXCEL_SAMPLES}/user-template.xlsx`;
const HEAD = ['登录名称', '用户名称', '部门编号', '用户邮箱', '手机号码', '用户性别', '账号状态'];

mkdirSync(OUT, { recursive: true });
const save = (name, buf) => writeFileSync(new URL(name, OUT), buf);

async function book(sheets, options) {
  const wb = new ExcelJS.Workbook();
  for (const { name, rows, hidden, styleOnlyRows = [] } of sheets) {
    const ws = wb.addWorksheet(name, hidden ? { state: 'hidden' } : undefined);
    rows.forEach((row, r) => {
      row.forEach((value, c) => {
        if (value !== undefined) {
          ws.getRow(r + 1).getCell(c + 1).value = value;
        }
      });
    });
    for (const r of styleOnlyRows) {
      ws.getRow(r).getCell(1).font = { bold: true };
    }
  }
  return Buffer.from(await wb.xlsx.writeBuffer(options));
}

const row = (u, n, d, e, m, s, st) => [u, n, d, e, m, s, st];

// c01 列序打乱、多一列、表头带空白
save(
  'c01-reorder-extra.xlsx',
  await book([
    {
      name: '用户列表',
      rows: [
        [' 手机号码 ', '备注', '登录名称', '账号状态', '用户名称', '部门编号', '用户性别', '用户邮箱'],
        ['15601691300', 'x', '  alice  ', '关闭', '爱丽丝', '3', '女', ' a@b.cn '],
      ],
    },
  ]),
);
// c02 类型：数值部门、空白邮箱、数值手机号、未知字典、空状态；文本部门带空白、前导零手机号
save(
  'c02-types.xlsx',
  await book([
    {
      name: '用户列表',
      rows: [HEAD, row('bob', '鲍勃', 3, '   ', 15601691300, '未知', null), row('carl', '卡尔', ' 4 ', 'c@d.cn', '0123', '男', '开启')],
    },
  ]),
);
// c03 中间有只带样式的空行、全是空白字符串的行
save(
  'c03-blank-rows.xlsx',
  await book([
    {
      name: '用户列表',
      rows: [HEAD, row('d1', 'D1', '1', null, null, '男', '开启'), [], row('d2', 'D2', '2', null, null, '女', '关闭'), row('  ', '  ', '  ', '  ', '  ', '  ', '  ')],
      styleOnlyRows: [3],
    },
  ]),
);
// c04 三个工作表（第三个隐藏），各一行
save(
  'c04-three-sheets.xlsx',
  await book([
    { name: '用户列表', rows: [HEAD, row('s1', 'S1', '1', null, null, '男', '开启')] },
    { name: '第二页', rows: [HEAD, row('s2', 'S2', '2', null, null, '女', '关闭')] },
    { name: '隐藏页', hidden: true, rows: [HEAD, row('s3', 'S3', '3', null, null, '男', '开启')] },
  ]),
);
// c05 只有表头
save('c05-header-only.xlsx', await book([{ name: '用户列表', rows: [HEAD] }]));
// c06 部门编号不是数字
save('c06-dept-abc.xlsx', await book([{ name: '用户列表', rows: [HEAD, row('e1', 'E1', 'abc', null, null, '男', '开启')] }]));
// c07 部门编号是小数、手机号是小数
save('c07-decimal.xlsx', await book([{ name: '用户列表', rows: [HEAD, row('f1', 'F1', 1.5, null, 1.25, '男', '开启')] }]));
// c08 公式单元格（带缓存结果）
save(
  'c08-formula.xlsx',
  await book([
    {
      name: '用户列表',
      rows: [HEAD, row({ formula: '"f"&"x"', result: 'fx' }, 'G1', { formula: '1+1', result: 2 }, null, null, '男', '开启')],
    },
  ]),
);
// c09 空文件；c10 不是 zip；c11 截断的 Java 样例
save('c09-empty.xlsx', Buffer.alloc(0));
save('c10-not-zip.xlsx', Buffer.from('hello, not a workbook\n'));
const sample = readFileSync(SAMPLE);
save('c11-truncated.xlsx', sample.subarray(0, Math.floor(sample.length * 0.6)));
// c12 第二个工作表的 XML 结束标签不匹配（第一个正常）
{
  const zip = await JSZip.loadAsync(await book([
    { name: '用户列表', rows: [HEAD, row('h1', 'H1', '1', null, null, '男', '开启')] },
    { name: '第二页', rows: [HEAD, row('h2', 'H2', '2', null, null, '女', '关闭')] },
  ]));
  const xml = await zip.file('xl/worksheets/sheet2.xml').async('string');
  zip.file('xl/worksheets/sheet2.xml', xml.replace('</sheetData>', '</sheetDta>'));
  save('c12-bad-xml-sheet2.xlsx', await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE' }));
}
// c13 Java 样例的 sheet1.xml 塞 2 MB 空白注释（压缩比约千倍，未超总量）
{
  const zip = await JSZip.loadAsync(sample);
  const name = Object.keys(zip.files).find((n) => /^xl\/worksheets\/sheet1\.xml$/.test(n));
  const xml = await zip.file(name).async('string');
  zip.file(name, xml.replace('<sheetData', `<!--${' '.repeat(2 * 1024 * 1024)}--><sheetData`));
  save('c13-ratio-bomb.xlsx', await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE', compressionOptions: { level: 9 } }));
}
// c14 同上但塞 300 MB（超过总量上限）；用 zlib 流式压缩，避免在内存里拼出整串
{
  const zip = await JSZip.loadAsync(sample);
  const name = 'xl/worksheets/sheet1.xml';
  const xml = await zip.file(name).async('string');
  const [before, after] = xml.split('<sheetData');
  const chunk = Buffer.alloc(16 * 1024 * 1024, 0x20);
  const deflate = zlib.createDeflateRaw({ level: 9 });
  const parts = [];
  deflate.on('data', (d) => parts.push(d));
  const done = new Promise((resolve) => deflate.on('end', resolve));
  deflate.write(Buffer.from(before + '<!--'));
  for (let i = 0; i < 300 / 16; i++) {
    deflate.write(chunk);
  }
  deflate.write(Buffer.from('--><sheetData' + after));
  deflate.end();
  await done;
  // 用 jszip 写出其余条目，再把 sheet1.xml 换成预先压好的数据（jszip 只接受已压缩数据时需要自己拼 zip，这里改用占位后替换）
  zip.file(name, 'PLACEHOLDER');
  const base = await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE' });
  save('c14-total-bomb.xlsx', replaceEntry(base, name, Buffer.concat(parts), before.length + 4 + 300 * 1024 * 1024 + 13 + after.length));
}
// c15 内联字符串（不用共享字符串表）
save(
  'c15-inline-strings.xlsx',
  await book([{ name: '用户列表', rows: [HEAD, row('i1', 'I1', '1', 'i@j.cn', '15601691300', '女', '开启')] }], { useSharedStrings: false }),
);
// c16 重复表头
save(
  'c16-dup-header.xlsx',
  await book([{ name: '用户列表', rows: [[...HEAD, '登录名称'], [...row('first', 'J1', '1', null, null, '男', '开启'), 'second']] }]),
);

// c19 CSV（Fesod 按文件头识别格式，不是 OLE2、zip 的按 CSV 读；Java 导入接受）
save('c19-users.csv', Buffer.from(`${HEAD.join(',')}\nk1,K1,1,k@l.cn,15601691300,女,开启\n`, 'utf8'));
// c17 Java 样例加 2700 个未引用的 99 KB 媒体条目（单条目低于压缩比的 100 KB 起算线，解压总量约 261 MB > 256 MB）
{
  const zip = await JSZip.loadAsync(sample);
  await registerBin(zip);
  const filler = Buffer.alloc(99 * 1024, 0x20);
  for (let i = 0; i < 2700; i++) {
    zip.file(`xl/media/filler${i}.bin`, filler);
  }
  save('c17-many-entries.xlsx', await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE', compressionOptions: { level: 9 } }));
}

// c18 Java 样例加 900 个 300 KB 媒体条目：每 100 字节一个伪随机字母，压缩比约 55 倍（低于 100），条目数低于 1000，解压总量约 264 MB
{
  const zip = await JSZip.loadAsync(sample);
  await registerBin(zip);
  let seed = 7;
  for (let i = 0; i < 900; i++) {
    const filler = Buffer.alloc(300 * 1024, 0x20);
    for (let p = 0; p < filler.length; p += 100) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      filler[p] = 0x61 + (seed % 26);
    }
    zip.file(`xl/media/filler${i}.bin`, filler);
  }
  save('c18-total-only.xlsx', await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE', compressionOptions: { level: 9 } }));
}

/** 给 .bin 登记内容类型，否则 POI 先以「没有内容类型」拒绝，测不到限额。 */
async function registerBin(zip) {
  const types = await zip.file('[Content_Types].xml').async('string');
  zip.file('[Content_Types].xml', types.replace('<Default ', '<Default Extension="bin" ContentType="application/octet-stream"/><Default '));
}

/** 把 zip 里某个条目替换成给定的 deflate 数据（重写本地头与中央目录；CRC 按占位计算不准确，只用于压缩比/总量检查样例）。 */
function replaceEntry(zipBuf, entryName, deflated, uncompressedSize) {
  const out = [];
  const central = [];
  let offset = 0;
  let pos = 0;
  while (zipBuf.readUInt32LE(pos) === 0x04034b50) {
    const nameLen = zipBuf.readUInt16LE(pos + 26);
    const extraLen = zipBuf.readUInt16LE(pos + 28);
    const compressed = zipBuf.readUInt32LE(pos + 18);
    const name = zipBuf.subarray(pos + 30, pos + 30 + nameLen).toString('utf8');
    const header = Buffer.from(zipBuf.subarray(pos, pos + 30 + nameLen + extraLen));
    let data = zipBuf.subarray(pos + 30 + nameLen + extraLen, pos + 30 + nameLen + extraLen + compressed);
    const flags = header.readUInt16LE(6);
    if (flags & 0x08) {
      throw new Error('样例不应使用数据描述符');
    }
    if (name === entryName) {
      data = deflated;
      header.writeUInt16LE(8, 8);
      header.writeUInt32LE(0, 14);
      header.writeUInt32LE(deflated.length, 18);
      header.writeUInt32LE(uncompressedSize, 22);
    }
    central.push({ name, header, offset, size: data.length });
    out.push(header, data);
    offset += header.length + data.length;
    pos += 30 + nameLen + extraLen + compressed;
  }
  const cdStart = offset;
  for (const { name, header, offset: local } of central) {
    const nameBuf = Buffer.from(name, 'utf8');
    const cd = Buffer.alloc(46);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    header.copy(cd, 6, 4, 30 - 4);
    cd.writeUInt16LE(nameBuf.length, 28);
    cd.writeUInt16LE(0, 30);
    cd.writeUInt32LE(local, 42);
    out.push(cd, nameBuf);
    offset += 46 + nameBuf.length;
  }
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(central.length, 8);
  eocd.writeUInt16LE(central.length, 10);
  eocd.writeUInt32LE(offset - cdStart, 12);
  eocd.writeUInt32LE(cdStart, 16);
  out.push(eocd);
  return Buffer.concat(out);
}

console.log('cases written');
