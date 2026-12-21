/**
 * 操作日志导出（OperateLogController#exportOperateLog，OperateLogRespVO）。「用户类型」只有 `@DictFormat`、没有 DictConvert
 * 转换器，Java 照写整数；操作人是 `@TransMethodResult` 填的昵称（`getOperateLogPage` 已填 `userName`）。
 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { OperateLogPageQuery, OperateLogRespVO, OperateLogService } from './operate-log.service.js';

/** `操作日志.xls`，工作表「数据列表」。 */
export const OPERATE_LOG_EXCEL: ExcelSheetDef<OperateLogRespVO> = {
  fileName: '操作日志.xls',
  sheetName: '数据列表',
  columns: [
    longColumn('日志编号', (row) => row.id),
    stringColumn('操作人', (row) => row.userName),
    integerColumn('用户类型', (row) => row.userType),
    stringColumn('操作模块类型', (row) => row.type),
    stringColumn('操作名', (row) => row.subType),
    longColumn('操作模块业务编号', (row) => row.bizId),
  ],
};

/** `GET /system/operate-log/export-excel`：权限 system:operate-log:export，`@Valid OperateLogPageReqVO`。 */
export function exportOperateLogExcel(
  logs: Pick<OperateLogService, 'getOperateLogPage'>,
  scope: TenantScope,
  query: OperateLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(OPERATE_LOG_EXCEL, query, (q) => logs.getOperateLogPage(scope, q), context);
}
