// 汇总对照结果：Java inspect 下 ExcelJS 模板与导出逐格相同；每个边界样例 ExcelJS（带 zip 检查）与 Java 读取结果同为相同行或同为失败。
// 写 out/compare.md，有意外差异时退出码为 1。
import { readFileSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

const read = (name) => readFileSync(new URL(`./out/${name}`, import.meta.url), 'utf8');

/** 已知且已说明的差异：Java 能读、ExcelJS 读取器拒绝。 */
const EXPECTED_DIFF = {
  'c10-not-zip.xlsx': 'Fesod 把非 OLE2、非 zip 的内容按 CSV 读（只有表头为空列表）；ExcelJS 读取器只收 xlsx，Rust 同样不读 CSV',
  'c19-users.csv': '同上：Java 导入接受 CSV，ExcelJS 读取器与 Rust 不接受',
  'c20-biff.xls': 'Java（POI HSSF）与 Rust（calamine）都读 Excel 97-2003；ExcelJS 不支持，需另选库或明确拒绝',
  'c18-total-only.xlsx': '总解压量 256 MB 是 Rust 已验收的额外上限，POI 没有',
};

const lines = ['# ExcelJS 4.4.0 与 Java 基线兼容性对照', ''];
let failed = false;

// ========== 写入：模板与导出 ==========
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
lines.push('## 写入（Java POI 逐格检查类型、值、格式、字体、填充、对齐、边框、行高、列宽）', '');
for (const kind of ['template', 'export']) {
  const out = [];
  walk(kind, inspect[`java-${kind}.xlsx`], inspect[`exceljs-${kind}.xlsx`], out);
  failed ||= out.length > 0;
  lines.push(`- ${kind}：${out.length === 0 ? '相同' : `${out.length} 处差异`}`, ...out.map((d) => `  - ${d}`));
}

// ========== 读取：共享样例 ==========
const samples = JSON.parse(read('exceljs-samples.json'));
lines.push('', '## 共享样例（预期 JSON）', '');
for (const name of ['user-template', 'user-optional-empty']) {
  failed ||= !samples[name].ok;
  lines.push(`- ${name}.xlsx：${samples[name].ok ? '相同' : '不同'}`);
}

// ========== 读取：边界与错误样例 ==========
const java = JSON.parse(read('java-read-cases.json'));
const node = read('exceljs-read-cases.jsonl')
  .trim()
  .split('\n')
  .map((line) => JSON.parse(line));
const brief = (r) => {
  if (!r) {
    return '无结果';
  }
  if (r.rows) {
    return `${r.rows.length} 行`;
  }
  return `失败 ${(r.error ?? 'crash').split('.').pop()}：${String(r.message ?? r.crash).replaceAll('|', '/').slice(0, 80)}`;
};
const outcome = (j, g) => {
  if (j?.rows && g?.rows) {
    return isDeepStrictEqual(j.rows, g.rows) ? 'same' : 'diff';
  }
  if (j?.error && g?.error) {
    return 'both-reject';
  }
  if (j?.rows && g?.error) {
    return 'node-rejects';
  }
  return 'diff';
};
lines.push('', '## 读取样例（Java ExcelUtils.read 与 ExcelJS 读取器）', '');
lines.push('| 样例 | Java | ExcelJS + zip 检查 | 结论 | ExcelJS 不检查 | 不检查耗时/峰值 RSS |', '|---|---|---|---|---|---|');
const notes = [];
for (const [file, j] of Object.entries(java)) {
  const g = node.find((l) => l.file === file && l.mode === 'guard')?.result;
  const n = node.find((l) => l.file === file && l.mode === 'noguard')?.result;
  const result = outcome(j, g);
  const known = result === 'node-rejects' && EXPECTED_DIFF[file];
  const ok = result === 'same' || result === 'both-reject' || known;
  failed ||= !ok;
  if (known) {
    notes.push(`- ${file}：${EXPECTED_DIFF[file]}`);
  }
  const label = ok ? `${result}${known ? '（已知）' : ''}` : `**${result}**`;
  lines.push(`| ${file} | ${brief(j)} | ${brief(g)} | ${label} | ${brief(n)} | ${n?.ms ?? '-'} ms / ${n?.maxRssMb ?? '-'} MB |`);
}
lines.push('', '已知差异：', '', ...notes);
lines.push('', failed ? '结果：有意外差异' : '结果：全部符合预期', '');
writeFileSync(new URL('./out/compare.md', import.meta.url), lines.join('\n'));
console.log(lines.join('\n'));
process.exitCode = failed ? 1 : 0;
