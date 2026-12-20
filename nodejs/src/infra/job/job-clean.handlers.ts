/**
 * infra 自带的三个清理任务：jobLogCleanJob、accessLogCleanJob、errorLogCleanJob（Java JobLogCleanJob、AccessLogCleanJob、
 * ErrorLogCleanJob，@TenantIgnore）。保留天数与每批条数是 Java 的常量。
 */
import type { DataSource } from 'typeorm';

import { cleanBefore } from '../../framework/db/clean.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { JobHandler } from '../../framework/job/scheduler.js';
import { getLogger } from '../../framework/config/logger.js';
import { API_ACCESS_LOG_TABLE, API_ERROR_LOG_TABLE } from '../logger/api-log.repository.js';
import type { JobLogService } from './job-log.service.js';

const logger = getLogger('job');

const CLEAN_RETAIN_DAY = 14;
const CLEAN_LIMIT = 100;

type Clean = (exceedDay: number, deleteLimit: number) => Promise<number>;

function cleanHandler(name: string, label: string, clean: Clean): JobHandler {
  return {
    name,
    async execute(): Promise<string> {
      const count = await clean(CLEAN_RETAIN_DAY, CLEAN_LIMIT);
      logger.info({}, `[execute][定时执行清理${label}数量 (${count}) 个]`);
      return `定时执行清理${label}数量 ${count} 个`;
    },
  };
}

export function infraCleanHandlers(logs: JobLogService, dataSource: DataSource, clock: ZoneClock): JobHandler[] {
  const cleanTable =
    (table: string): Clean =>
    (exceedDay, deleteLimit) =>
      cleanBefore(dataSource.manager, clock, table, 'create_time', exceedDay, deleteLimit);
  return [
    cleanHandler('jobLogCleanJob', '定时任务日志', (exceedDay, deleteLimit) => logs.cleanJobLog(exceedDay, deleteLimit)),
    cleanHandler('accessLogCleanJob', '访问日志', cleanTable(API_ACCESS_LOG_TABLE)),
    cleanHandler('errorLogCleanJob', '错误日志', cleanTable(API_ERROR_LOG_TABLE)),
  ];
}
