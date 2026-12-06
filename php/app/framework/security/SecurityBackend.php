<?php

declare(strict_types=1);

namespace app\framework\security;

use app\framework\datapermission\DeptDataPermission;

/**
 * 认证、授权与租户校验的业务能力，对应 Java OAuth2TokenCommonApi、PermissionCommonApi、TenantFrameworkService。
 * framework 只定义接口，由 system 实现，在容器绑定里注入（php/AGENTS.md 第 3 节）。
 */
interface SecurityBackend
{
    /**
     * 校验访问令牌。令牌不存在或过期时抛 ServiceException（调用方按匿名处理）；数据库故障等其它异常照常抛出。
     */
    public function checkAccessToken(string $token): LoginUser;

    /**
     * 用户在租户内是否拥有任一权限（PermissionService#hasAnyPermissions）。
     *
     * @param list<string> $permissions
     */
    public function hasAnyPermissions(LoginUser $user, int $tenantId, array $permissions): bool;

    /**
     * 校验租户存在、启用且未过期；不合法时抛 ServiceException（TenantFrameworkService#validTenant）。
     */
    public function validTenant(int $tenantId): void;

    /**
     * 管理员在租户内的部门数据权限（PermissionCommonApi#getDeptDataPermission）。
     */
    public function getDeptDataPermission(LoginUser $user, int $tenantId): DeptDataPermission;
}
