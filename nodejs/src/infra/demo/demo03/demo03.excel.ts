/** 学生导出（Demo03Student*Controller#exportDemo03StudentExcel，Demo03Student*RespVO，normal、erp、inner 相同）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../../framework/excel/excel-writer.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { DEMO_SEX_DICT_TYPE } from '../demo.common.js';
import type { Demo03Student, Demo03StudentPageQuery } from './demo03.repository.js';

/** `学生.xls`，工作表「数据」。 */
export const DEMO03_STUDENT_EXCEL: ExcelSheetDef<Demo03Student> = {
  fileName: '学生.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    stringColumn('名字', (row) => row.name),
    dictColumn('性别', DEMO_SEX_DICT_TYPE, (row) => row.sex),
    dateTimeColumn('出生日期', (row) => row.birthday),
    stringColumn('简介', (row) => row.description),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** 三个学生服务共有的分页方法。 */
export interface Demo03StudentPager {
  getDemo03StudentPage(ts: TenantScope, req: Demo03StudentPageQuery): Promise<PageResult<Demo03Student>>;
}

/** `GET /infra/demo03-student-{normal,erp,inner}/export-excel`：权限 infra:demo03-student:export，`@Valid` 分页参数，pageSize 改成 -1 查全部。 */
export function exportDemo03StudentExcel(
  students: Demo03StudentPager,
  ts: TenantScope,
  query: Demo03StudentPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(DEMO03_STUDENT_EXCEL, query, (q) => students.getDemo03StudentPage(ts, q), context);
}
