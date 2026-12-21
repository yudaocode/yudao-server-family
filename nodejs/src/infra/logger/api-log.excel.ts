/**
 * API 访问日志、API 错误日志导出（ApiAccessLogController#exportApiAccessLogExcel、ApiErrorLogController#exportApiErrorLogExcel）。
 * 错误日志的「处理用户编号」在 Java VO 里是 Integer，写数值单元格。
 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { InfraExcelDictTypes } from '../enums/excel-dict-types.js';
import type { ApiAccessLog, ApiAccessLogPageQuery, ApiErrorLog, ApiErrorLogPageQuery } from './api-log.repository.js';
import type { ApiLogService } from './api-log.service.js';

/** `API 访问日志.xls`，工作表「数据」。 */
export const API_ACCESS_LOG_EXCEL: ExcelSheetDef<ApiAccessLog> = {
  fileName: 'API 访问日志.xls',
  sheetName: '数据',
  columns: [
    longColumn('日志主键', (row) => row.id),
    stringColumn('链路追踪编号', (row) => row.traceId),
    longColumn('用户编号', (row) => row.userId),
    dictColumn('用户类型', InfraExcelDictTypes.USER_TYPE, (row) => row.userType),
    stringColumn('应用名', (row) => row.applicationName),
    stringColumn('请求方法名', (row) => row.requestMethod),
    stringColumn('请求地址', (row) => row.requestUrl),
    stringColumn('请求参数', (row) => row.requestParams),
    stringColumn('响应结果', (row) => row.responseBody),
    stringColumn('用户 IP', (row) => row.userIp),
    stringColumn('浏览器 UA', (row) => row.userAgent),
    stringColumn('操作模块', (row) => row.operateModule),
    stringColumn('操作名', (row) => row.operateName),
    dictColumn('操作分类', InfraExcelDictTypes.OPERATE_TYPE, (row) => row.operateType),
    dateTimeColumn('开始请求时间', (row) => row.beginTime),
    dateTimeColumn('结束请求时间', (row) => row.endTime),
    integerColumn('执行时长', (row) => row.duration),
    integerColumn('结果码', (row) => row.resultCode),
    stringColumn('结果提示', (row) => row.resultMsg),
  ],
};

/** `API 错误日志.xls`，工作表「数据」。 */
export const API_ERROR_LOG_EXCEL: ExcelSheetDef<ApiErrorLog> = {
  fileName: 'API 错误日志.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    stringColumn('链路追踪编号', (row) => row.traceId),
    longColumn('用户编号', (row) => row.userId),
    dictColumn('用户类型', InfraExcelDictTypes.USER_TYPE, (row) => row.userType),
    stringColumn('应用名', (row) => row.applicationName),
    stringColumn('请求方法名', (row) => row.requestMethod),
    stringColumn('请求地址', (row) => row.requestUrl),
    stringColumn('请求参数', (row) => row.requestParams),
    stringColumn('用户 IP', (row) => row.userIp),
    stringColumn('浏览器 UA', (row) => row.userAgent),
    dateTimeColumn('异常发生时间', (row) => row.exceptionTime),
    stringColumn('异常名', (row) => row.exceptionName),
    stringColumn('异常导致的消息', (row) => row.exceptionMessage),
    stringColumn('异常导致的根消息', (row) => row.exceptionRootCauseMessage),
    stringColumn('异常的栈轨迹', (row) => row.exceptionStackTrace),
    stringColumn('异常发生的类全名', (row) => row.exceptionClassName),
    stringColumn('异常发生的类文件', (row) => row.exceptionFileName),
    stringColumn('异常发生的方法名', (row) => row.exceptionMethodName),
    integerColumn('异常发生的方法所在行', (row) => row.exceptionLineNumber),
    dictColumn('处理状态', InfraExcelDictTypes.API_ERROR_LOG_PROCESS_STATUS, (row) => row.processStatus),
    dateTimeColumn('处理时间', (row) => row.processTime),
    // Java VO 里是 Integer，写数值单元格
    integerColumn('处理用户编号', (row) => (row.processUserId === null ? null : Number(row.processUserId))),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /infra/api-access-log/export-excel`：权限 infra:api-access-log:export，`@Valid ApiAccessLogPageReqVO`。 */
export function exportApiAccessLogExcel(
  logs: Pick<ApiLogService, 'getAccessLogPage'>,
  ts: TenantScope,
  query: ApiAccessLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(API_ACCESS_LOG_EXCEL, query, (q) => logs.getAccessLogPage(ts, q), context);
}

/** `GET /infra/api-error-log/export-excel`：权限 infra:api-error-log:export，`@Valid ApiErrorLogPageReqVO`。 */
export function exportApiErrorLogExcel(
  logs: Pick<ApiLogService, 'getErrorLogPage'>,
  ts: TenantScope,
  query: ApiErrorLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(API_ERROR_LOG_EXCEL, query, (q) => logs.getErrorLogPage(ts, q), context);
}
