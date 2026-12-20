/**
 * Infra 模块启动时需要的表与列（只读检查，见 framework/db/schema-check.ts）。
 */
import type { SchemaRequirements } from '../framework/db/schema-check.js';
import {
  CODEGEN_COLUMN_COLUMNS,
  CODEGEN_COLUMN_TABLE,
  CODEGEN_TABLE_COLUMNS,
  CODEGEN_TABLE_TABLE,
} from './codegen/codegen.repository.js';
import { CONFIG_TABLE } from './config/config.repository.js';
import { DATA_SOURCE_CONFIG_COLUMNS, DATA_SOURCE_CONFIG_TABLE } from './datasource/data-source-config.repository.js';
import {
  FILE_COLUMNS,
  FILE_CONFIG_COLUMNS,
  FILE_CONFIG_TABLE,
  FILE_CONTENT_COLUMNS,
  FILE_CONTENT_TABLE,
  FILE_TABLE,
} from './file/file.repository.js';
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
  [DATA_SOURCE_CONFIG_TABLE]: unique([...DATA_SOURCE_CONFIG_COLUMNS, ...AUDIT]),
  [CONFIG_TABLE]: ['id', 'category', 'type', 'name', 'config_key', 'value', 'visible', 'remark', ...AUDIT],
  [API_ACCESS_LOG_TABLE]: unique([...API_ACCESS_LOG_COLUMNS, ...API_LOG_BASE_COLUMNS]),
  [API_ERROR_LOG_TABLE]: unique([...API_ERROR_LOG_COLUMNS, ...API_LOG_BASE_COLUMNS]),
  [JOB_TABLE]: unique([...JOB_COLUMNS, ...AUDIT]),
  [JOB_LOG_TABLE]: unique([...JOB_LOG_COLUMNS, ...AUDIT]),
  [FILE_CONFIG_TABLE]: unique([...FILE_CONFIG_COLUMNS, ...AUDIT]),
  [FILE_TABLE]: unique([...FILE_COLUMNS, ...AUDIT]),
  [FILE_CONTENT_TABLE]: unique([...FILE_CONTENT_COLUMNS, ...AUDIT]),
  [CODEGEN_TABLE_TABLE]: unique([...CODEGEN_TABLE_COLUMNS, ...AUDIT]),
  [CODEGEN_COLUMN_TABLE]: unique([...CODEGEN_COLUMN_COLUMNS, ...AUDIT]),
};
