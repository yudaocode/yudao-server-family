<?php

declare(strict_types=1);

namespace app\system\security;

use app\framework\datapermission\DeptDataPermission;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;
use app\framework\tenant\TenantScope;
use app\system\oauth2\OAuth2TokenService;
use app\system\permission\grant\PermissionService;
use app\system\tenant\TenantService;

/**
 * framework 安全接口的 system 实现（Java OAuth2TokenCommonApi、PermissionCommonApi、TenantFrameworkService）。
 */
final class SystemSecurityBackend implements SecurityBackend
{
    public function __construct(
        private readonly OAuth2TokenService $tokens,
        private readonly PermissionService $permissions,
        private readonly TenantService $tenants,
    ) {}

    public function checkAccessToken(string $token): LoginUser
    {
        return $this->tokens->checkAccessToken($token);
    }

    public function hasAnyPermissions(LoginUser $user, int $tenantId, array $permissions): bool
    {
        return $this->permissions->hasAnyPermissions(TenantScope::of($tenantId), $user->id, $permissions);
    }

    public function validTenant(int $tenantId): void
    {
        $this->tenants->validTenant($tenantId);
    }

    public function getDeptDataPermission(LoginUser $user, int $tenantId): DeptDataPermission
    {
        return $this->permissions->getDeptDataPermission(TenantScope::of($tenantId), $user->id);
    }
}
