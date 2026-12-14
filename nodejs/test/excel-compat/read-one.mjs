// node read-one.mjs <xlsx> <guard|noguard>：单进程读取一个文件，输出 {rows} 或 {error, message}，附耗时与峰值 RSS。
import { readFileSync } from 'node:fs';

import { readUserImport } from './exceljs-user.mjs';

const [file, mode] = process.argv.slice(2);
const started = process.hrtime.bigint();
let result;
try {
  const rows = await readUserImport(readFileSync(file), { guard: mode !== 'noguard' });
  result = { rows };
} catch (error) {
  result = { error: error.constructor.name, message: String(error.message).slice(0, 300) };
}
result.ms = Number((process.hrtime.bigint() - started) / 1_000_000n);
result.maxRssMb = Math.round(process.resourceUsage().maxRSS / 1024);
console.log(JSON.stringify(result));
