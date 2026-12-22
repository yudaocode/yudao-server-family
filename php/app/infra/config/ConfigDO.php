<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\db\Db;

/**
 * infra_config 的一行（Java ConfigDO，@TenantIgnore，没有 tenant_id，所有租户共用）。visible 是 bit(1)。
 */
final readonly class ConfigDO
{
    public function __construct(
        public int $id,
        public string $category,
        public int $type,
        public string $name,
        public string $configKey,
        public string $value,
        public bool $visible,
        public ?string $remark,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['category'],
            (int) $row['type'],
            (string) $row['name'],
            (string) $row['config_key'],
            (string) $row['value'],
            Db::bit($row['visible']),
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * ConfigRespVO（ConfigConvert：configKey 对应 key）。
     *
     * @return array{
     *     id: int, category: string, name: string, key: string, value: string, type: int, visible: bool,
     *     remark: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'category' => $this->category,
            'name' => $this->name,
            'key' => $this->configKey,
            'value' => $this->value,
            'type' => $this->type,
            'visible' => $this->visible,
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }
}
