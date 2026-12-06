<?php

declare(strict_types=1);

namespace app\framework\security;

/**
 * 登录用户，对应 Java LoginUser。每个请求、每条常驻进程消息各自持有，不放进静态属性。
 */
final readonly class LoginUser
{
    public const int USER_TYPE_MEMBER = 1;
    public const int USER_TYPE_ADMIN = 2;

    /**
     * @param list<string> $scopes
     * @param array<string, string> $info 访问令牌里的用户信息（nickname、deptId）
     */
    public function __construct(
        public int $id,
        public int $userType,
        public int $tenantId,
        public array $scopes,
        public \DateTimeImmutable $expiresTime,
        public array $info,
        public ?int $visitTenantId = null,
    ) {}

    /**
     * 是否正在访问其它租户（visit-tenant-id）。
     */
    public function isVisiting(): bool
    {
        return $this->visitTenantId !== null && $this->visitTenantId !== $this->tenantId;
    }

    public function withVisitTenant(?int $visitTenantId): self
    {
        return new self($this->id, $this->userType, $this->tenantId, $this->scopes, $this->expiresTime, $this->info, $visitTenantId);
    }
}
