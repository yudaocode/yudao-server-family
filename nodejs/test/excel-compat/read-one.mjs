// node read-one.mjs <xlsx> <guard|noguard>：单进程读取一个文件，输出 {rows} 或 {error, message[, rowIndex, columnIndex]}，
// 附耗时与峰值 RSS。Long（bigint）按十进制文本输出。
import { readFileSync } from 'node:fs';

import { readUserImport } from './exceljs-user.mjs';
import { stringifyExact } from './harness.mjs';

const [file, mode] = process.argv.slice(2);
const started = process.hrtime.bigint();
let result;
try {
  const rows = await readUserImport(readFileSync(file), { guard: mode !== 'noguard' });
  result = { rows };
} catch (error) {
  result = { error: error.constructor.name, message: String(error.message).slice(0, 300) };
  if (error.rowIndex !== undefined) {
    result.rowIndex = error.rowIndex;
    result.columnIndex = error.columnIndex;
  }
}
result.ms = Number((process.hrtime.bigint() - started) / 1_000_000n);
result.maxRssMb = Math.round(process.resourceUsage().maxRSS / 1024);
console.log(stringifyExact(result));
