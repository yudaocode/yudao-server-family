<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\db\Db;

/**
 * system_tenant 的一行（Java TenantDO）。websites 是 StringListTypeHandler 的 `List<String>` 列：库里用 `,` 连接，读取
 * 时按 `,` 拆分、去掉各段首尾空白并丢弃空段（Hutool StrUtil.splitTrim），NULL 读成 null。
 */
final readonly class TenantDO
{
    /**
     * @param list<string>|null $websites
     */
    public function __construct(
        public int $id,
        public string $name,
        public int $status,
        public ?array $websites,
        public \DateTimeImmutable $expireTime,
        public int $packageId = 0,
        public string $contactName = '',
        public ?string $contactMobile = null,
        public ?int $contactUserId = null,
        public int $accountCount = 0,
        public ?\DateTimeImmutable $createTime = null,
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
            self::splitWebsites(isset($row['websites']) ? (string) $row['websites'] : null),
            Db::parseTime((string) $row['expire_time'], $zone) ?? throw new \UnexpectedValueException('租户缺少过期时间'),
            (int) ($row['package_id'] ?? 0),
            (string) ($row['contact_name'] ?? ''),
            isset($row['contact_mobile']) ? (string) $row['contact_mobile'] : null,
            isset($row['contact_user_id']) ? (int) $row['contact_user_id'] : null,
            (int) ($row['account_count'] ?? 0),
            Db::parseTime(isset($row['create_time']) ? (string) $row['create_time'] : null, $zone),
        );
    }

    /**
     * @return list<string>|null
     */
    public static function splitWebsites(?string $text): ?array
    {
        if ($text === null) {
            return null;
        }

        return array_values(array_filter(array_map('trim', explode(',', $text)), static fn(string $part): bool => $part !== ''));
    }

    /**
     * StringListTypeHandler 写入：Hutool CollUtil.join 用 `,` 连接，null 成员写成文本 `null`（StrJoiner 默认
     * NullMode.NULL_STRING），空串成员写成空段。
     *
     * @param list<string|null>|null $websites
     */
    public static function joinWebsites(?array $websites): ?string
    {
        return $websites === null ? null : implode(',', array_map(static fn(?string $website): string => $website ?? 'null', $websites));
    }

    /**
     * TenantRespVO（管理接口填全部字段）。
     *
     * @return array{
     *     id: int, name: string, contactName: string, contactMobile: ?string, status: int,
     *     websites: list<string>|null, packageId: int, expireTime: \DateTimeImmutable, accountCount: int,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'contactName' => $this->contactName,
            'contactMobile' => $this->contactMobile,
            'status' => $this->status,
            'websites' => $this->websites,
            'packageId' => $this->packageId,
            'expireTime' => $this->expireTime,
            'accountCount' => $this->accountCount,
            'createTime' => $this->createTime,
        ];
    }
}
