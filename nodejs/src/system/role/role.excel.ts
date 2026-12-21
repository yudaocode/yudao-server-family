/** 角色导出（RoleController#export，RoleRespVO）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dictColumn, integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { RolePageQuery, RoleRow } from './role.repository.js';
import type { RoleService } from './role.service.js';

/** `角色数据.xls`，工作表「数据」。 */
export const ROLE_EXCEL: ExcelSheetDef<RoleRow> = {
  fileName: '角色数据.xls',
  sheetName: '数据',
  columns: [
    longColumn('角色序号', (row) => row.id),
    stringColumn('角色名称', (row) => row.name),
    stringColumn('角色标志', (row) => row.code),
    integerColumn('角色排序', (row) => row.sort),
    dictColumn('角色状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
    dictColumn('数据范围', ExcelDictTypes.DATA_SCOPE, (row) => row.dataScope),
  ],
};

/** `GET /system/role/export-excel`：权限 system:role:export，`@Validated RolePageReqVO`（分页接口没有 @Valid）。 */
export function exportRoleExcel(
  roles: Pick<RoleService, 'getRolePage'>,
  ts: TenantScope,
  query: RolePageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(ROLE_EXCEL, query, (q) => roles.getRolePage(ts, q), context);
}
