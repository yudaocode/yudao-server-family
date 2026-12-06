/**
 * framework 需要、由 system 实现的认证与授权能力（Java OAuth2TokenCommonApi、PermissionCommonApi、
 * TenantFrameworkService）。framework 只定义接口与注入令牌，system 提供实现，app.module 装配。
 */
import type { DeptDataPermission } from '../datapermission/data-permission.js';
import type { LoginUser } from './login-user.js';

export interface SecurityBackend {
  /**
   * 校验访问令牌（OAuth2TokenCommonApi#checkAccessToken）。令牌不存在或过期时抛 ServiceException，调用方按匿名处理；
   * 其它错误（数据库故障）按系统异常拒绝请求。
   */
  checkAccessToken(token: string): Promise<LoginUser>;
  /** 用户在租户内是否拥有任一权限（PermissionService#hasAnyPermissions）。 */
  hasAnyPermissions(user: LoginUser, tenantId: bigint, permissions: readonly string[]): Promise<boolean>;
  /** 租户存在、启用且未过期（TenantFrameworkService#validTenant），不满足时抛 ServiceException。 */
  validTenant(tenantId: bigint): Promise<void>;
  /** 用户在租户内的部门数据权限（PermissionCommonApi#getDeptDataPermission）。 */
  getDeptDataPermission(tenantId: bigint, userId: bigint): Promise<DeptDataPermission>;
}

export const SECURITY_BACKEND = Symbol('SECURITY_BACKEND');
