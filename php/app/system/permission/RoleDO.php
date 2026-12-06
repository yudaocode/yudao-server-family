<?php

declare(strict_types=1);

namespace app\system\permission;

/**
 * system_role 的一行（权限判定用到的列）。
 */
final readonly class RoleDO
{
    public function __construct(
        public int $id,
        public string $code,
        public int $status,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row): self
    {
        return new self((int) $row['id'], (string) $row['code'], (int) $row['status']);
    }
}
