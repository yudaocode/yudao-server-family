<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * 路由的访问规则：是否免登录（@PermitAll）、是否忽略租户（@TenantIgnore）与权限码（@PreAuthorize）。
 */
final readonly class Access
{
    /**
     * @param list<string> $permissions 空表示只要求登录
     * @param bool $pathPermitAll 模块 AuthorizeRequestsCustomizer 按路径放行（不限 HTTP 方法），隐式的 HEAD 同样免登录
     */
    private function __construct(
        public bool $permitAll,
        public bool $tenantIgnore,
        public array $permissions,
        public bool $pathPermitAll = false,
    ) {}

    /** 需要登录、校验租户（默认）。 */
    public static function authenticated(): self
    {
        return new self(false, false, []);
    }

    /** 免登录，仍校验租户（如登录接口）。 */
    public static function permitAll(): self
    {
        return new self(true, false, []);
    }

    /** 免登录且忽略租户。 */
    public static function permitAllTenantIgnore(): self
    {
        return new self(true, true, []);
    }

    /**
     * 免登录、忽略租户，且由模块按路径放行（目前只有文件下载 `/admin-api/infra/file/{configId}/get/**`，Infra
     * SecurityConfiguration 按通配的单段路径放行）：HEAD 同样免登录。
     */
    public static function pathPermitAllTenantIgnore(): self
    {
        return new self(true, true, [], true);
    }

    /** 需要登录并拥有任一权限码，对应 @PreAuthorize("@ss.hasPermission('…')")。 */
    public static function permission(string ...$permissions): self
    {
        return new self(false, false, array_values($permissions));
    }

    /**
     * GET 映射隐式接受的 HEAD：@PermitAll 只按映射登记的方法放行，HEAD 仍要登录；按路径放行的路由不限方法，HEAD
     * 同样免登录。
     */
    public function forHead(): self
    {
        return new self($this->pathPermitAll, $this->tenantIgnore, $this->permissions, $this->pathPermitAll);
    }
}
