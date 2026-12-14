// 共享样例的 ExcelJS 读取对照预期 JSON，并写出模板与导出文件供 Java 基线检查。
import { readFileSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

import { readUserImport, writeSheet, USER_IMPORT_FIELDS, USER_EXPORT_FIELDS, TEMPLATE_ROWS, EXPORT_ROWS } from './exceljs-user.mjs';

const DIR = `${process.env.EXCEL_SAMPLES}/`;
const OUT = new URL('./out/', import.meta.url);
const report = {};
let failed = false;
for (const name of ['user-template', 'user-optional-empty']) {
  const expected = JSON.parse(readFileSync(`${DIR}${name}.json`, 'utf8'));
  const actual = await readUserImport(readFileSync(`${DIR}${name}.xlsx`));
  const ok = isDeepStrictEqual(actual, expected.javaImportRows);
  failed ||= !ok;
  report[name] = { ok, actual, expected: expected.javaImportRows };
}
writeFileSync(new URL('exceljs-template.xlsx', OUT), await writeSheet('用户列表', USER_IMPORT_FIELDS, TEMPLATE_ROWS));
writeFileSync(new URL('exceljs-export.xlsx', OUT), await writeSheet('数据', USER_EXPORT_FIELDS, EXPORT_ROWS));
// 自身回读模板：ExcelJS 写、ExcelJS 读
report.roundTrip = await readUserImport(readFileSync(new URL('exceljs-template.xlsx', OUT)));
writeFileSync(new URL('exceljs-samples.json', OUT), JSON.stringify(report, null, 2));
console.log(failed ? 'SAMPLES MISMATCH' : 'SAMPLES OK');
process.exitCode = failed ? 1 : 0;
