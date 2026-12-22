<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\db\Db;

/**
 * infra_file 的一行（Java FileDO，@TenantIgnore，没有 tenant_id，所有租户共用）。config_id、name、type 列可为 null。
 */
final readonly class FileDO
{
    public function __construct(
        public int $id,
        public ?int $configId,
        public ?string $name,
        public string $path,
        public string $url,
        public ?string $type,
        public int $size,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            $row['config_id'] === null ? null : (int) $row['config_id'],
            $row['name'] === null ? null : (string) $row['name'],
            (string) $row['path'],
            (string) $row['url'],
            $row['type'] === null ? null : (string) $row['type'],
            (int) $row['size'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * FileRespVO（BeanUtils.toBean 同名拷贝）。
     *
     * @return array{
     *     id: int, configId: ?int, path: string, name: ?string, url: string, type: ?string, size: int,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'configId' => $this->configId,
            'path' => $this->path,
            'name' => $this->name,
            'url' => $this->url,
            'type' => $this->type,
            'size' => $this->size,
            'createTime' => $this->createTime,
        ];
    }
}
