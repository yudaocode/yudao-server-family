/** 登录日志导出（LoginLogController#exportLoginLog，LoginLogRespVO；userId、userType、traceId 不导出）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import type { LoginLogPageQuery, LoginLogRespVO, LoginLogService } from './login-log.service.js';

/** `登录日志.xls`，工作表「数据列表」。 */
export const LOGIN_LOG_EXCEL: ExcelSheetDef<LoginLogRespVO> = {
  fileName: '登录日志.xls',
  sheetName: '数据列表',
  columns: [
    longColumn('日志主键', (row) => row.id),
    dictColumn('日志类型', ExcelDictTypes.LOGIN_TYPE, (row) => row.logType),
    stringColumn('用户账号', (row) => row.username),
    dictColumn('登录结果', ExcelDictTypes.LOGIN_RESULT, (row) => row.result),
    stringColumn('登录 IP', (row) => row.userIp),
    stringColumn('浏览器 UA', (row) => row.userAgent),
    dateTimeColumn('登录时间', (row) => row.createTime),
  ],
};

/** `GET /system/login-log/export-excel`：权限 system:login-log:export，`@Valid LoginLogPageReqVO`。 */
export function exportLoginLogExcel(
  logs: Pick<LoginLogService, 'getLoginLogPage'>,
  scope: TenantScope,
  query: LoginLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(LOGIN_LOG_EXCEL, query, (q) => logs.getLoginLogPage(scope, q), context);
}
