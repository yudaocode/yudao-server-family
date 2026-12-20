/**
 * System 模块的表映射：表名、行类型与行转换。查询只取需要的列（列名同 SQL），审计字段由应用写入。
 *
 * 忽略租户的表（对应 Java @TenantIgnore 的实体，查询不加 tenant_id 条件）：
 *   - system_tenant：TenantDO 标注 @TenantIgnore，本身没有 tenant_id 列；
 *   - system_oauth2_client：OAuth2ClientDO 没有 tenant_id 列（TenantBaseDO 之外的 BaseDO）；
 *   - system_menu：MenuDO 标注 @TenantIgnore，菜单全局共享；
 *   - system_notify_template：NotifyTemplateDO 标注 @TenantIgnore，表里没有 tenant_id 列（见 notify/notify.schema.ts）。
 *   - system_sms_channel、system_sms_template、system_sms_log、system_sms_code：四个短信 DO 都标注 @TenantIgnore（见
 *     sms/sms.repository.ts；验证码行的 tenant_id 由应用显式写入并比对）。
 *   - system_mail_account、system_mail_template、system_mail_log：三个邮件 DO 都标注 @TenantIgnore，表里没有 tenant_id
 *     列（见 mail/mail.repository.ts）。
 * 按令牌值识别访问令牌、刷新令牌时显式忽略租户（Java selectByAccessToken / selectByRefreshToken 标注
 * @TenantIgnore），见 oauth2/token.repository.ts。
 */
import { bitToBoolean, nonNullIds, parseNullableLongSet, toBigInt, toBigIntOrNull, toInt, toStringOrNull } from '../../framework/db/columns.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';

export const Tables = {
  USERS: 'system_users',
  TENANT: 'system_tenant',
  TENANT_PACKAGE: 'system_tenant_package',
  ROLE: 'system_role',
  MENU: 'system_menu',
  USER_ROLE: 'system_user_role',
  DEPT: 'system_dept',
  POST: 'system_post',
  USER_POST: 'system_user_post',
  DICT_TYPE: 'system_dict_type',
  DICT_DATA: 'system_dict_data',
  ROLE_MENU: 'system_role_menu',
  LOGIN_LOG: 'system_login_log',
  OPERATE_LOG: 'system_operate_log',
  OAUTH2_CLIENT: 'system_oauth2_client',
  OAUTH2_ACCESS_TOKEN: 'system_oauth2_access_token',
  OAUTH2_REFRESH_TOKEN: 'system_oauth2_refresh_token',
  OAUTH2_CODE: 'system_oauth2_code',
  NOTICE: 'system_notice',
  NOTIFY_TEMPLATE: 'system_notify_template',
  NOTIFY_MESSAGE: 'system_notify_message',
  SOCIAL_CLIENT: 'system_social_client',
  SOCIAL_USER: 'system_social_user',
  SOCIAL_USER_BIND: 'system_social_user_bind',
  SMS_CHANNEL: 'system_sms_channel',
  SMS_TEMPLATE: 'system_sms_template',
  SMS_LOG: 'system_sms_log',
  SMS_CODE: 'system_sms_code',
  MAIL_ACCOUNT: 'system_mail_account',
  MAIL_TEMPLATE: 'system_mail_template',
  MAIL_LOG: 'system_mail_log',
} as const;

type Row = Record<string, unknown>;

/** AdminUserDO 里登录纵切用到的字段。 */
export interface AdminUser {
  id: bigint;
  username: string;
  password: string;
  nickname: string;
  deptId: bigint | null;
  email: string | null;
  avatar: string | null;
  status: number;
  tenantId: bigint;
}

export const ADMIN_USER_COLUMNS = ['id', 'username', 'password', 'nickname', 'dept_id', 'email', 'avatar', 'status', 'tenant_id'];

export function toAdminUser(row: Row): AdminUser {
  return {
    id: toBigInt(row.id),
    username: String(row.username),
    password: String(row.password),
    nickname: String(row.nickname),
    deptId: toBigIntOrNull(row.dept_id),
    email: toStringOrNull(row.email),
    avatar: toStringOrNull(row.avatar),
    status: toInt(row.status),
    tenantId: toBigInt(row.tenant_id),
  };
}

/** TenantDO。 */
export interface Tenant {
  id: bigint;
  name: string;
  status: number;
  expireTime: Date;
}

export const TENANT_COLUMNS = ['id', 'name', 'status', 'expire_time'];

export function toTenant(row: Row, clock: ZoneClock): Tenant {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    status: toInt(row.status),
    expireTime: clock.parse(String(row.expire_time)),
  };
}

/** RoleDO 里权限判定与数据权限用到的字段。 */
export interface Role {
  id: bigint;
  code: string;
  status: number;
  dataScope: number | null;
  dataScopeDeptIds: bigint[] | null;
}

export const ROLE_AUTH_COLUMNS = ['id', 'code', 'status', 'data_scope', 'data_scope_dept_ids'];

export function toRole(row: Row): Role {
  return {
    id: toBigInt(row.id),
    code: String(row.code),
    status: toInt(row.status),
    dataScope: row.data_scope === null || row.data_scope === undefined ? null : toInt(row.data_scope),
    // Java 写入的历史行可能含 null 成员（`[null]`、`[139,null]`）：只用有效编号组成数据范围
    dataScopeDeptIds: deptIdsOrNull(parseNullableLongSet(row.data_scope_dept_ids)),
  };
}

function deptIdsOrNull(ids: Array<bigint | null> | null): bigint[] | null {
  return ids === null ? null : nonNullIds(ids);
}

/** MenuDO.ID_ROOT：根菜单的编号。 */
export const MENU_ID_ROOT = 0n;

/** MenuDO。 */
export interface Menu {
  id: bigint;
  name: string;
  permission: string;
  type: number;
  sort: number;
  parentId: bigint;
  path: string | null;
  icon: string | null;
  component: string | null;
  componentName: string | null;
  status: number;
  visible: boolean;
  keepAlive: boolean;
  alwaysShow: boolean;
}

export const MENU_COLUMNS = [
  'id',
  'name',
  'permission',
  'type',
  'sort',
  'parent_id',
  'path',
  'icon',
  'component',
  'component_name',
  'status',
  'visible',
  'keep_alive',
  'always_show',
];

export function toMenu(row: Row): Menu {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    permission: String(row.permission),
    type: toInt(row.type),
    sort: toInt(row.sort),
    parentId: toBigInt(row.parent_id),
    path: toStringOrNull(row.path),
    icon: toStringOrNull(row.icon),
    component: toStringOrNull(row.component),
    componentName: toStringOrNull(row.component_name),
    status: toInt(row.status),
    visible: bitToBoolean(row.visible),
    keepAlive: bitToBoolean(row.keep_alive),
    alwaysShow: bitToBoolean(row.always_show),
  };
}

/** OAuth2ClientDO 里签发令牌用到的字段。 */
export interface OAuth2Client {
  clientId: string;
  status: number;
  accessTokenValiditySeconds: number;
  refreshTokenValiditySeconds: number;
}

export function toOAuth2Client(row: Row): OAuth2Client {
  return {
    clientId: String(row.client_id),
    status: toInt(row.status),
    accessTokenValiditySeconds: toInt(row.access_token_validity_seconds),
    refreshTokenValiditySeconds: toInt(row.refresh_token_validity_seconds),
  };
}

/** OAuth2RefreshTokenDO。 */
export interface OAuth2RefreshToken {
  id: bigint;
  userId: bigint;
  refreshToken: string;
  userType: number;
  clientId: string;
  scopes: string | null;
  expiresTime: Date;
  tenantId: bigint;
}

export const REFRESH_TOKEN_COLUMNS = [
  'id',
  'user_id',
  'refresh_token',
  'user_type',
  'client_id',
  'scopes',
  'expires_time',
  'tenant_id',
];

export function toRefreshToken(row: Row, clock: ZoneClock): OAuth2RefreshToken {
  return {
    id: toBigInt(row.id),
    userId: toBigInt(row.user_id),
    refreshToken: String(row.refresh_token),
    userType: toInt(row.user_type),
    clientId: String(row.client_id),
    scopes: toStringOrNull(row.scopes),
    expiresTime: clock.parse(String(row.expires_time)),
    tenantId: toBigInt(row.tenant_id),
  };
}

/** OAuth2AccessTokenDO。 */
export interface OAuth2AccessToken {
  id: bigint;
  userId: bigint;
  userType: number;
  userInfo: string;
  accessToken: string;
  refreshToken: string;
  clientId: string;
  scopes: string | null;
  expiresTime: Date;
  tenantId: bigint;
}

export const ACCESS_TOKEN_COLUMNS = [
  'id',
  'user_id',
  'user_type',
  'user_info',
  'access_token',
  'refresh_token',
  'client_id',
  'scopes',
  'expires_time',
  'tenant_id',
];

export function toAccessToken(row: Row, clock: ZoneClock): OAuth2AccessToken {
  return {
    id: toBigInt(row.id),
    userId: toBigInt(row.user_id),
    userType: toInt(row.user_type),
    userInfo: String(row.user_info),
    accessToken: String(row.access_token),
    refreshToken: String(row.refresh_token),
    clientId: String(row.client_id),
    scopes: toStringOrNull(row.scopes),
    expiresTime: clock.parse(String(row.expires_time)),
    tenantId: toBigInt(row.tenant_id),
  };
}

/** 查询选择列：`alias.col AS col`，便于 getRawMany 按列名取值。 */
export function selectColumns(alias: string, columns: readonly string[]): string[] {
  return columns.map((column) => `${alias}.${column} AS ${column}`);
}
