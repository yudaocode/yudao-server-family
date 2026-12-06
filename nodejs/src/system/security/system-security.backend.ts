/**
 * framework 的认证与授权能力由 system 实现（Java OAuth2TokenCommonApi、PermissionCommonApi、TenantFrameworkService）。
 */
import { Inject, Injectable } from '@nestjs/common';

import type { DeptDataPermission } from '../../framework/datapermission/data-permission.js';
import type { LoginUser } from '../../framework/security/login-user.js';
import type { SecurityBackend } from '../../framework/security/security-backend.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { OAuth2TokenService } from '../oauth2/oauth2-token.service.js';
import { PermissionService } from '../permission/permission.service.js';
import { TenantService } from '../tenant/tenant.service.js';

@Injectable()
export class SystemSecurityBackend implements SecurityBackend {
  constructor(
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(TenantService) private readonly tenants: TenantService,
  ) {}

  checkAccessToken(token: string): Promise<LoginUser> {
    return this.tokens.checkAccessToken(token);
  }

  hasAnyPermissions(user: LoginUser, tenantId: bigint, permissions: readonly string[]): Promise<boolean> {
    return this.permissions.hasAnyPermissions(TenantScope.of(tenantId), user.id, permissions);
  }

  validTenant(tenantId: bigint): Promise<void> {
    return this.tenants.validTenant(tenantId);
  }

  getDeptDataPermission(tenantId: bigint, userId: bigint): Promise<DeptDataPermission> {
    return this.permissions.getDeptDataPermission(TenantScope.of(tenantId), userId);
  }
}
