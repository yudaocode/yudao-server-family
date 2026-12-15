// 共享样例的 ExcelJS 读取对照预期 JSON（Long 按十进制文本精确比较），写出模板、导出与日期样例供 Java 基线检查，
// 并断言 ExcelJS 回读自己写的模板等于写入的行。结果写到本轮目录的 exceljs-samples.json；
// 有不一致时退出码 3（结果已写出），其它异常为生成未完成（Node 默认退出码 1），run.sh 都会中止。
import { readFileSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

import {
  readUserImport,
  writeSheet,
  USER_IMPORT_FIELDS,
  USER_EXPORT_FIELDS,
  TEMPLATE_ROWS,
  EXPORT_ROWS,
  DATE_ROWS,
  LOGIN_LOG_FIELDS,
  LOGIN_LOG_ROWS,
  excelDownloadHeaders,
} from './exceljs-user.mjs';
import { exactRows, outPath, parseExact, stringifyExact } from './harness.mjs';

const DIR = process.env.EXCEL_SAMPLES;
if (!DIR) {
  throw new Error('需要 EXCEL_SAMPLES');
}
const report = {};
let failed = false;
for (const name of ['user-template', 'user-optional-empty']) {
  const expected = parseExact(readFileSync(`${DIR}/${name}.json`, 'utf8'));
  const actual = exactRows(await readUserImport(readFileSync(`${DIR}/${name}.xlsx`)));
  const ok = isDeepStrictEqual(actual, expected.javaImportRows);
  failed ||= !ok;
  report[name] = { ok, actual, expected: expected.javaImportRows };
}
writeFileSync(outPath('exceljs-template.xlsx'), await writeSheet('用户列表', USER_IMPORT_FIELDS, TEMPLATE_ROWS));
writeFileSync(outPath('exceljs-export.xlsx'), await writeSheet('数据', USER_EXPORT_FIELDS, EXPORT_ROWS));
writeFileSync(outPath('exceljs-dates.xlsx'), await writeSheet('数据', USER_EXPORT_FIELDS, DATE_ROWS));
// LoginLogController#exportLoginLog：ExcelUtils.write(response, "登录日志.xls", "数据列表", LoginLogRespVO.class, …)
writeFileSync(outPath('exceljs-login-log.xlsx'), await writeSheet('数据列表', LOGIN_LOG_FIELDS, LOGIN_LOG_ROWS));
writeFileSync(outPath('exceljs-login-log.headers.json'), JSON.stringify(excelDownloadHeaders('登录日志.xls'), null, 2));
// 自身回读模板：ExcelJS 写、ExcelJS 读，应等于写入的行（按导入 VO 的字段）
const expectedTemplate = exactRows(
  TEMPLATE_ROWS.map((row) => Object.fromEntries(USER_IMPORT_FIELDS.map((f) => [f.key, row[f.key] ?? null]))),
);
const roundTrip = exactRows(await readUserImport(readFileSync(outPath('exceljs-template.xlsx'))));
const roundTripOk = isDeepStrictEqual(roundTrip, expectedTemplate);
failed ||= !roundTripOk;
report.roundTrip = { ok: roundTripOk, actual: roundTrip, expected: expectedTemplate };
writeFileSync(outPath('exceljs-samples.json'), stringifyExact(report, 2));
console.log(failed ? 'SAMPLES MISMATCH' : 'SAMPLES OK');
process.exitCode = failed ? 3 : 0;
