<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\db\Db;

/**
 * system_tenant 的一行（登录与守卫用到的列）。
 */
final readonly class TenantDO
{
    public function __construct(
        public int $id,
        public string $name,
        public int $status,
        public string $websites,
        public \DateTimeImmutable $expireTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (int) $row['status'],
            (string) ($row['websites'] ?? ''),
            Db::parseTime((string) $row['expire_time'], $zone) ?? throw new \UnexpectedValueException('租户缺少过期时间'),
        );
    }
}
