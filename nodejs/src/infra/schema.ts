/**
 * Infra 模块启动时需要的表与列（只读检查，见 framework/db/schema-check.ts）。
 */
import type { SchemaRequirements } from '../framework/db/schema-check.js';
import { CONFIG_TABLE } from './config/config.repository.js';
import {
  API_ACCESS_LOG_COLUMNS,
  API_ACCESS_LOG_TABLE,
  API_ERROR_LOG_COLUMNS,
  API_ERROR_LOG_TABLE,
  API_LOG_BASE_COLUMNS,
} from './logger/api-log.repository.js';
import { JOB_COLUMNS, JOB_LOG_COLUMNS, JOB_LOG_TABLE, JOB_TABLE } from './job/job.repository.js';

const AUDIT = ['creator', 'create_time', 'updater', 'update_time', 'deleted'];

/** 去重后的列（API 日志的查询列里已有 create_time）。 */
const unique = (columns: string[]): string[] => [...new Set(columns)];

export const INFRA_SCHEMA: SchemaRequirements = {
  [CONFIG_TABLE]: ['id', 'category', 'type', 'name', 'config_key', 'value', 'visible', 'remark', ...AUDIT],
  [API_ACCESS_LOG_TABLE]: unique([...API_ACCESS_LOG_COLUMNS, ...API_LOG_BASE_COLUMNS]),
  [API_ERROR_LOG_TABLE]: unique([...API_ERROR_LOG_COLUMNS, ...API_LOG_BASE_COLUMNS]),
  [JOB_TABLE]: unique([...JOB_COLUMNS, ...AUDIT]),
  [JOB_LOG_TABLE]: unique([...JOB_LOG_COLUMNS, ...AUDIT]),
};
