/**
 * System 模块启动时需要的表与列（只读检查，见 framework/db/schema-check.ts）。
 */
import type { SchemaRequirements } from '../framework/db/schema-check.js';
import { ACCESS_TOKEN_COLUMNS, ADMIN_USER_COLUMNS, MENU_COLUMNS, REFRESH_TOKEN_COLUMNS, Tables } from './entity/tables.js';

const AUDIT = ['creator', 'create_time', 'updater', 'update_time', 'deleted'];

export const SYSTEM_SCHEMA: SchemaRequirements = {
  [Tables.USERS]: [...ADMIN_USER_COLUMNS, 'login_ip', 'login_date', ...AUDIT],
  [Tables.TENANT]: ['id', 'name', 'status', 'expire_time', 'websites', 'deleted'],
  [Tables.ROLE]: ['id', 'code', 'status', 'tenant_id', 'deleted'],
  [Tables.MENU]: [...MENU_COLUMNS, 'deleted'],
  [Tables.USER_ROLE]: ['id', 'user_id', 'role_id', 'tenant_id', 'deleted'],
  [Tables.ROLE_MENU]: ['id', 'role_id', 'menu_id', 'tenant_id', 'deleted'],
  [Tables.LOGIN_LOG]: [
    'log_type',
    'trace_id',
    'user_id',
    'user_type',
    'username',
    'result',
    'user_ip',
    'user_agent',
    'tenant_id',
    ...AUDIT,
  ],
  [Tables.OAUTH2_CLIENT]: [
    'client_id',
    'status',
    'access_token_validity_seconds',
    'refresh_token_validity_seconds',
    'deleted',
  ],
  [Tables.OAUTH2_ACCESS_TOKEN]: [...ACCESS_TOKEN_COLUMNS, ...AUDIT],
  [Tables.OAUTH2_REFRESH_TOKEN]: [...REFRESH_TOKEN_COLUMNS, ...AUDIT],
};
