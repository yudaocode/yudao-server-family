/**
 * 登录用户与安全相关常量，对应 Java LoginUser、UserTypeEnum、SecurityProperties 默认值。
 */
import { hasText, javaTrim } from '../common/util/string/string.js';

/** UserTypeEnum：会员 1、管理员 2。 */
export const UserType = {
  MEMBER: 1,
  ADMIN: 2,
} as const;

/** yudao.security.token-header / token-parameter 默认值。 */
export const TOKEN_HEADER = 'authorization';
export const TOKEN_PARAMETER = 'token';
export const AUTHORIZATION_BEARER = 'Bearer';
/** TenantContextWebFilter 读取的租户头、TenantVisitContextInterceptor 读取的切换租户头。 */
export const TENANT_ID_HEADER = 'tenant-id';
export const VISIT_TENANT_ID_HEADER = 'visit-tenant-id';
/** 切换租户需要的权限码。 */
export const VISIT_TENANT_PERMISSION = 'system:tenant:visit';

/** 当前请求的登录用户（Java LoginUser）。编号都是 Java Long，用 bigint。 */
export interface LoginUser {
  readonly id: bigint;
  readonly userType: number;
  readonly tenantId: bigint;
  readonly scopes: readonly string[];
  readonly expiresTime: Date;
  /** userInfo 里的字符串字段（管理员为 nickname、deptId）。 */
  readonly info: Readonly<Record<string, string>>;
  /** 切换租户后的目标租户（TenantVisitContextInterceptor），没有切换时为 null。 */
  readonly visitTenantId: bigint | null;
}

/** 是否正在访问其它租户（切换租户后跳过功能权限判定）。 */
export function isVisiting(user: LoginUser): boolean {
  return user.visitTenantId !== null && user.visitTenantId !== user.tenantId;
}

/**
 * SecurityFrameworkUtils#obtainAuthorization：先取请求头，为空再取 token 参数；没有可见字符时视为没有令牌；
 * 含 `Bearer `（区分大小写）时取其后的部分并按 String#trim 去掉首尾空白，否则原样返回。
 */
export function obtainAuthorization(header: string, parameter: string): string {
  const token = header !== '' ? header : parameter;
  if (!hasText(token)) {
    return '';
  }
  const index = token.indexOf(`${AUTHORIZATION_BEARER} `);
  return index >= 0 ? javaTrim(token.slice(index + AUTHORIZATION_BEARER.length + 1)) : token;
}
