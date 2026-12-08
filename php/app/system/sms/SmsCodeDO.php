<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\db\Db;

/**
 * system_sms_code 的一行（Java SmsCodeDO，@TenantIgnore）。tenant_id 是签发验证码的租户（同 Go；Java 恒为 0）。
 */
final readonly class SmsCodeDO
{
    public function __construct(
        public int $id,
        public string $mobile,
        public string $code,
        public int $scene,
        public int $todayIndex,
        public int $used,
        public \DateTimeImmutable $createTime,
        public int $tenantId,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        $createTime = Db::parseTime((string) $row['create_time'], $zone);
        assert($createTime !== null);

        return new self(
            (int) $row['id'],
            (string) $row['mobile'],
            (string) $row['code'],
            (int) $row['scene'],
            (int) $row['today_index'],
            (int) $row['used'],
            $createTime,
            (int) $row['tenant_id'],
        );
    }
}
