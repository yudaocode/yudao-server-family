/** 租户导出（TenantController#exportTenantExcel，TenantRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { TenantPageQuery, TenantRow } from './tenant-admin.repository.js';
import type { TenantAdminService } from './tenant-admin.service.js';

/** `租户.xls`，工作表「数据」。 */
export const TENANT_EXCEL: ExcelSheetDef<TenantRow> = {
  fileName: '租户.xls',
  sheetName: '数据',
  columns: [
    longColumn('租户编号', (row) => row.id),
    stringColumn('租户名', (row) => row.name),
    stringColumn('联系人', (row) => row.contactName),
    stringColumn('联系手机', (row) => row.contactMobile),
    dictColumn('状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /system/tenant/export-excel`：权限 system:tenant:export，`@Valid TenantPageReqVO`。 */
export function exportTenantExcel(
  tenants: Pick<TenantAdminService, 'getTenantPage'>,
  query: TenantPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(TENANT_EXCEL, query, (q) => tenants.getTenantPage(q), context);
}
