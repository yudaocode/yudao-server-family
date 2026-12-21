/** 定时任务、任务日志导出（JobController#exportJobExcel、JobLogController#exportJobLogExcel）。 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, integerColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { InfraExcelDictTypes } from '../enums/excel-dict-types.js';
import type { JobLogService } from './job-log.service.js';
import type { Job, JobLog, JobLogPageQuery, JobPageQuery } from './job.repository.js';
import type { JobService } from './job.service.js';

/** `定时任务.xls`，工作表「数据」。 */
export const JOB_EXCEL: ExcelSheetDef<Job> = {
  fileName: '定时任务.xls',
  sheetName: '数据',
  columns: [
    longColumn('任务编号', (row) => row.id),
    stringColumn('任务名称', (row) => row.name),
    dictColumn('任务状态', InfraExcelDictTypes.JOB_STATUS, (row) => row.status),
    stringColumn('处理器的名字', (row) => row.handlerName),
    stringColumn('处理器的参数', (row) => row.handlerParam),
    stringColumn('CRON 表达式', (row) => row.cronExpression),
    integerColumn('监控超时时间', (row) => row.monitorTimeout),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `任务日志.xls`，工作表「数据」。 */
export const JOB_LOG_EXCEL: ExcelSheetDef<JobLog> = {
  fileName: '任务日志.xls',
  sheetName: '数据',
  columns: [
    longColumn('日志编号', (row) => row.id),
    longColumn('任务编号', (row) => row.jobId),
    stringColumn('处理器的名字', (row) => row.handlerName),
    stringColumn('处理器的参数', (row) => row.handlerParam),
    integerColumn('第几次执行', (row) => row.executeIndex),
    dateTimeColumn('开始执行时间', (row) => row.beginTime),
    dateTimeColumn('结束执行时间', (row) => row.endTime),
    integerColumn('执行时长', (row) => row.duration),
    dictColumn('任务状态', InfraExcelDictTypes.JOB_LOG_STATUS, (row) => row.status),
    stringColumn('结果数据', (row) => row.result),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /infra/job/export-excel`：权限 infra:job:export，`@Valid JobPageReqVO`。 */
export function exportJobExcel(jobs: Pick<JobService, 'getJobPage'>, query: JobPageQuery, context: ExcelWriteContext): Promise<ExcelDownload> {
  return exportPageExcel(JOB_EXCEL, query, (q) => jobs.getJobPage(q), context);
}

/** `GET /infra/job-log/export-excel`：权限 infra:job:export（Java 如此），`@Valid JobLogPageReqVO`。 */
export function exportJobLogExcel(
  logs: Pick<JobLogService, 'getJobLogPage'>,
  query: JobLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(JOB_LOG_EXCEL, query, (q) => logs.getJobLogPage(q), context);
}
