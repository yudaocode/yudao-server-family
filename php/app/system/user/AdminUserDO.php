<?php

declare(strict_types=1);

namespace app\system\user;

/**
 * system_users 的一行（登录与权限信息用到的列）。
 */
final readonly class AdminUserDO
{
    public function __construct(
        public int $id,
        public string $username,
        public string $password,
        public string $nickname,
        public ?string $avatar,
        public ?int $deptId,
        public ?string $email,
        public int $status,
        public int $tenantId,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['username'],
            (string) $row['password'],
            (string) $row['nickname'],
            isset($row['avatar']) ? (string) $row['avatar'] : null,
            isset($row['dept_id']) ? (int) $row['dept_id'] : null,
            isset($row['email']) ? (string) $row['email'] : null,
            (int) $row['status'],
            (int) $row['tenant_id'],
        );
    }
}
