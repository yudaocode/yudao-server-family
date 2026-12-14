// 汇总本轮目录的对照结果：Java inspect 下 ExcelJS 模板、导出、日期样例逐格相同；共享样例与 ExcelJS 自身回读相同；
// 每个读取样例 ExcelJS（带 zip 检查）与 Java 结果同为相同行（Long 按十进制文本比较），或同为失败且失败类别相同
// （转换失败还要求同一行、列）。写 compare.md（含耗时）与 result.json（不含耗时，两次运行可直接比较）。
// 退出码：0 全部符合预期；1 有意外差异；2 产物不完整（生成未完成）。
import { closeSync, existsSync, openSync, readFileSync, readSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

import { TEMPLATE_ROWS, USER_IMPORT_FIELDS } from './exceljs-user.mjs';
import { exactRows, outPath, parseExact, stringifyExact } from './harness.mjs';

const REQUIRED = [
  'inspect-compare.json',
  'exceljs-samples.json',
  'java-read-cases.json',
  'exceljs-read-cases.jsonl',
  'java-template.headers.json',
  'java-export.headers.json',
  'long-cases.json',
];
const missing = REQUIRED.filter((name) => !existsSync(outPath(name)));
if (missing.length > 0) {
  console.error(`产物不完整（生成未完成）：缺少 ${missing.join('、')}`);
  process.exit(2);
}
const read = (name) => readFileSync(outPath(name), 'utf8');

/** 已知且已说明的差异。 */
const EXPECTED_DIFF = {
  'c10-not-zip.xlsx': {
    outcome: 'node-rejects',
    note: 'Fesod 把非 OLE2、非 zip 的内容按 CSV 读（只有表头为空列表）；ExcelJS 读取器只收 xlsx，Rust 同样不读 CSV',
  },
  'c19-users.csv': { outcome: 'node-rejects', note: '同上：Java 导入接受 CSV，ExcelJS 读取器与 Rust 不接受' },
  'c20-biff.xls': {
    outcome: 'node-rejects',
    note: '真正的 Excel 97-2003（BIFF，OLE2 容器）：Java（POI HSSF）与 Rust（calamine）都读；ExcelJS 不支持，需另选库或明确拒绝',
  },
  'c18-total-only.xlsx': { outcome: 'node-rejects', note: '总解压量 256 MB 是 Rust 已验收的额外上限，POI 没有' },
  'c27-dept-numeric-18-digits.xlsx': {
    outcome: 'diff',
    note: '数值单元格 <v> 原文 18 位有效数字且落在舍入边界：Fesod 用原文舍入到 15 位，ExcelJS 4.4.0 读取时已 parseFloat，只能对 double 的最短表示舍入（见下方部门编号表）；不超过 17 位有效数字的原文（Excel、按 double 写出的写入方）结果相同（c23、c24）',
  },
};

const lines = ['# ExcelJS 4.4.0 与 Java 基线兼容性对照', ''];
const result = { write: {}, headers: {}, samples: {}, read: {}, deptId: {} };
let failed = false;

// ========== 写入：模板、导出、日期 ==========
const inspect = JSON.parse(read('inspect-compare.json'));
function walk(path, a, b, out) {
  if (isDeepStrictEqual(a, b)) {
    return;
  }
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      walk(`${path}.${key}`, a[key], b[key], out);
    }
    return;
  }
  out.push(`${path}: java=${JSON.stringify(a ?? null)} exceljs=${JSON.stringify(b ?? null)}`);
}
lines.push('## 写入（Java 端为真实 ExcelUtils.write；POI 逐格检查类型、值、格式、字体、填充、对齐、边框、行高、列宽）', '');
for (const kind of ['template', 'export', 'dates']) {
  const java = inspect[`java-${kind}.xlsx`];
  const node = inspect[`exceljs-${kind}.xlsx`];
  const out = [];
  if (!java || !node) {
    out.push('缺少 inspect 结果');
  } else {
    walk(kind, java, node, out);
  }
  failed ||= out.length > 0;
  const cells = java?.sheets.flatMap((s) => s.rows.flatMap((r) => r.cells)) ?? [];
  const numeric = cells.filter((c) => c.type === 'NUMERIC').map((c) => c.value);
  result.write[kind] = { cells: cells.length, numeric: numeric.length, diffs: out };
  const extra = kind === 'dates' ? `；日期单元格 ${numeric.length} 个，其中 -1（1900 年以前）${numeric.filter((v) => v === -1).length} 个，最小正值 ${Math.min(...numeric.filter((v) => v >= 0))}，最大 ${Math.max(...numeric)}` : '';
  lines.push(`- ${kind}：${cells.length} 个单元格，${out.length === 0 ? '相同' : `${out.length} 处差异`}${extra}`, ...out.slice(0, 40).map((d) => `  - ${d}`));
}
// 响应头：模板与共享样例（真实 HTTP 下载）的 Content-Disposition、Content-Type 相同，说明调用参数同 UserController
const shared = parseExact(readFileSync(`${process.env.EXCEL_SAMPLES}/user-template.json`, 'utf8'));
const headerChecks = {
  template: [JSON.parse(read('java-template.headers.json')), { 'Content-Disposition': shared.contentDisposition, contentType: shared.contentType }],
  export: [
    JSON.parse(read('java-export.headers.json')),
    { 'Content-Disposition': `attachment;filename=${encodeURIComponent('用户数据.xls')}`, contentType: 'application/vnd.ms-excel;charset=UTF-8' },
  ],
};
for (const [kind, [actual, expected]] of Object.entries(headerChecks)) {
  const ok = isDeepStrictEqual(actual, expected);
  failed ||= !ok;
  result.headers[kind] = { ok, actual };
  lines.push(`- ${kind} 响应头：${ok ? '同预期' : '**不同**'} ${JSON.stringify(actual)}`);
}

// ========== 读取：共享样例与自身回读 ==========
const samples = parseExact(read('exceljs-samples.json'));
lines.push('', '## 共享样例（预期 JSON，Long 按十进制文本）与 ExcelJS 自身回读', '');
for (const name of ['user-template', 'user-optional-empty', 'roundTrip']) {
  const ok = samples[name]?.ok === true;
  failed ||= !ok;
  result.samples[name] = ok;
  lines.push(`- ${name}：${ok ? '相同' : '不同'}`);
}

// ========== 读取：边界与错误样例 ==========
const java = parseExact(read('java-read-cases.json'));
const node = read('exceljs-read-cases.jsonl')
  .trim()
  .split('\n')
  .map((line) => parseExact(line));
const TEMPLATE_EXPECTED = exactRows(
  TEMPLATE_ROWS.map((row) => Object.fromEntries(USER_IMPORT_FIELDS.map((f) => [f.key, row[f.key] ?? null]))),
);
/** 应读出模板两行的文件：ExcelJS 写的模板、Java 模板与 ExcelJS 模板改名为 Vue 下载名 .xls（内容仍是 OOXML）、真正的 BIFF。 */
const EXPECTED_ROWS = {
  'exceljs-template.xlsx': TEMPLATE_EXPECTED,
  '用户导入模版.xls': TEMPLATE_EXPECTED,
  '用户导入模版-exceljs.xls': TEMPLATE_EXPECTED,
  'c20-biff.xls': TEMPLATE_EXPECTED,
};
const casePath = (file) => (file === 'exceljs-template.xlsx' ? outPath(file) : outPath('cases', file));
function contentKind(file) {
  const fd = openSync(casePath(file), 'r');
  const head = Buffer.alloc(8);
  const n = readSync(fd, head, 0, 8, 0);
  closeSync(fd);
  if (n === 0) {
    return '空';
  }
  if (head.readUInt32LE(0) === 0x04034b50) {
    return 'zip';
  }
  if (n === 8 && head.equals(Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]))) {
    return 'OLE2';
  }
  return '其它';
}
const brief = (r) => {
  if (!r) {
    return '无结果';
  }
  if (r.rows) {
    return `${r.rows.length} 行`;
  }
  const at = r.rowIndex !== undefined ? `[${r.rowIndex},${r.columnIndex}]` : '';
  return `失败${at} ${(r.error ?? 'crash').split('.').pop()}：${String(r.message ?? r.crash).replaceAll('|', '/').slice(0, 80)}`;
};
const javaCategory = (j) => {
  if (j.rowIndex !== undefined) {
    return 'convert';
  }
  return /Zip bomb|potentially malicious/.test(j.root ?? '') ? 'zip-limit' : 'corrupt';
};
const nodeCategory = (g) => {
  if (g.error === 'ExcelReadError') {
    return 'convert';
  }
  if (g.error === 'ZipGuardError') {
    return /^不是 zip|损坏|被截断|不支持/.test(g.message) ? 'corrupt' : 'zip-limit';
  }
  return g.crash ? 'crash' : 'corrupt';
};
const outcome = (j, g) => {
  if (j?.rows && g?.rows) {
    return isDeepStrictEqual(j.rows, g.rows) ? 'same' : 'diff';
  }
  if (j?.error && (g?.error || g?.crash)) {
    const jc = javaCategory(j);
    const gc = nodeCategory(g);
    if (jc !== gc) {
      return `reject-category:${jc}/${gc}`;
    }
    if (jc === 'convert' && (j.rowIndex !== g.rowIndex || j.columnIndex !== g.columnIndex)) {
      return 'reject-position';
    }
    return `both-reject:${jc}`;
  }
  if (j?.rows && (g?.error || g?.crash)) {
    return 'node-rejects';
  }
  return 'diff';
};
lines.push('', '## 读取样例（Java ExcelUtils.read 与 ExcelJS 读取器）', '');
lines.push('| 样例 | 内容 | Java | ExcelJS + zip 检查 | 结论 | ExcelJS 不检查 | 不检查耗时/峰值 RSS |', '|---|---|---|---|---|---|---|');
const notes = [];
for (const [file, j] of Object.entries(java)) {
  const g = node.find((l) => l.file === file && l.mode === 'guard')?.result;
  const n = node.find((l) => l.file === file && l.mode === 'noguard')?.result;
  let res = outcome(j, g);
  const expectedRows = EXPECTED_ROWS[file];
  if (expectedRows && !isDeepStrictEqual(j?.rows, expectedRows)) {
    res = 'java-unexpected-rows';
  } else if (expectedRows && g?.rows && !isDeepStrictEqual(g.rows, expectedRows)) {
    res = 'node-unexpected-rows';
  }
  const known = EXPECTED_DIFF[file]?.outcome === res;
  const ok = res === 'same' || res.startsWith('both-reject:') || known;
  failed ||= !ok;
  if (EXPECTED_DIFF[file] && !known) {
    notes.push(`- ${file}：**预期 ${EXPECTED_DIFF[file].outcome}，实际 ${res}**`);
  } else if (known) {
    notes.push(`- ${file}：${EXPECTED_DIFF[file].note}`);
  }
  const kind = contentKind(file);
  result.read[file] = { content: kind, outcome: res, ok, java: brief(j), exceljs: brief(g), noguard: brief(n).replace(/：.*/, '') };
  const label = ok ? `${res}${known ? '（已知）' : ''}` : `**${res}**`;
  lines.push(`| ${file} | ${kind} | ${brief(j)} | ${brief(g)} | ${label} | ${brief(n)} | ${n?.ms ?? '-'} ms / ${n?.maxRssMb ?? '-'} MB |`);
}
lines.push('', '已知差异：', '', ...notes);

// ========== 部门编号（Long）逐行：输入、Java、ExcelJS，十进制文本 ==========
const longCases = JSON.parse(read('long-cases.json'));
lines.push('', '## 部门编号精确值（导入，Long 十进制文本；与导出编号分开）', '');
lines.push('| 样例 | 登录名 | 单元格 | 输入 | Java | ExcelJS | 一致 |', '|---|---|---|---|---|---|---|');
for (const [file, inputs] of Object.entries(longCases)) {
  const jRows = java[file]?.rows ?? [];
  const gRows = node.find((l) => l.file === file && l.mode === 'guard')?.result?.rows ?? [];
  const entries = [];
  for (const { username, cell, input } of inputs) {
    const jv = jRows.find((r) => r.username === username)?.deptId ?? null;
    const gv = gRows.find((r) => r.username === username)?.deptId ?? null;
    entries.push({ username, cell, input, java: jv, exceljs: gv, same: jv === gv });
    lines.push(`| ${file} | ${username} | ${cell} | \`${input}\` | \`${jv}\` | \`${gv}\` | ${jv === gv ? '是' : '**否**'} |`);
  }
  result.deptId[file] = entries;
}

lines.push('', failed ? '结果：有意外差异' : '结果：全部符合预期', '');
writeFileSync(outPath('compare.md'), lines.join('\n'));
writeFileSync(outPath('result.json'), `${stringifyExact({ ok: !failed, ...result }, 2)}\n`);
console.log(lines.join('\n'));
process.exitCode = failed ? 1 : 0;
