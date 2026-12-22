<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\db\Db;
use app\infra\file\client\FileClientConfig;

/**
 * infra_file_config 的一行（Java FileConfigDO，@TenantIgnore，没有 tenant_id，所有租户共用）。master 是 bit(1)。
 *
 * config 列由 FileClientConfigTypeHandler 在读出每一行时解析，解析失败时整个查询报错（按系统异常），这里在构造时解析。
 * 它继承 MyBatis-Plus 3.5.18.1 的 AbstractJsonTypeHandler：`StringUtils.isBlank(json) ? null : parse(json)`，空串与只含
 * Character.isWhitespace 字符的历史值读成 null（不解析、不报错），该行照常可读、可改、可删。
 */
final readonly class FileConfigDO
{
    public function __construct(
        public int $id,
        public string $name,
        public int $storage,
        public bool $master,
        public ?FileClientConfig $config,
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
            (string) $row['name'],
            (int) $row['storage'],
            Db::bit($row['master']),
            self::parseConfig($row['config'] === null ? null : (string) $row['config']),
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * AbstractJsonTypeHandler#getNullableResult：MyBatis-Plus StringUtils.isBlank（null、空串、全是 Character.isWhitespace）
     * 时为 null，即 Spring StringUtils.hasText 为假（Db::hasText）；否则交给 FileClientConfigTypeHandler#parse。
     */
    public static function parseConfig(?string $text): ?FileClientConfig
    {
        return $text === null || !Db::hasText($text) ? null : FileClientConfig::fromStored($text);
    }

    /**
     * FileConfigRespVO：config 按 Jackson 输出（`@class` 在前、字段按声明顺序），库里为空白时是 null。
     *
     * @return array{
     *     id: int, name: string, storage: int, master: bool, config: array<string, mixed>|null, remark: ?string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'storage' => $this->storage,
            'master' => $this->master,
            'config' => $this->config?->toArray(),
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }
}
