/** 示例联系人导出（Demo01ContactController#exportDemo01ContactExcel，Demo01ContactRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { DEMO_SEX_DICT_TYPE } from '../demo.common.js';
import type { Demo01Contact, Demo01ContactPageQuery } from './demo01-contact.repository.js';
import type { Demo01ContactService } from './demo01-contact.service.js';

/** `示例联系人.xls`，工作表「数据」。 */
export const DEMO01_CONTACT_EXCEL: ExcelSheetDef<Demo01Contact> = {
  fileName: '示例联系人.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    stringColumn('名字', (row) => row.name),
    dictColumn('性别', DEMO_SEX_DICT_TYPE, (row) => row.sex),
    dateTimeColumn('出生年', (row) => row.birthday),
    stringColumn('简介', (row) => row.description),
    stringColumn('头像', (row) => row.avatar),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /infra/demo01-contact/export-excel`：权限 infra:demo01-contact:export，`@Valid Demo01ContactPageReqVO`，pageSize 改成 -1 查全部。 */
export function exportDemo01ContactExcel(
  contacts: Pick<Demo01ContactService, 'getDemo01ContactPage'>,
  ts: TenantScope,
  query: Demo01ContactPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(DEMO01_CONTACT_EXCEL, query, (q) => contacts.getDemo01ContactPage(ts, q), context);
}
