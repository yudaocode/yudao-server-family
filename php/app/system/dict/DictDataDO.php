<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\db\Db;

/**
 * system_dict_data 的一行（Java DictDataDO，@TenantIgnore，没有 tenant_id）。
 */
final readonly class DictDataDO
{
    public function __construct(
        public int $id,
        public int $sort,
        public string $label,
        public string $value,
        public string $dictType,
        public int $status,
        public ?string $colorType,
        public ?string $cssClass,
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
            (int) $row['sort'],
            (string) $row['label'],
            (string) $row['value'],
            (string) $row['dict_type'],
            (int) $row['status'],
            $row['color_type'] === null ? null : (string) $row['color_type'],
            $row['css_class'] === null ? null : (string) $row['css_class'],
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * DictDataRespVO。
     *
     * @return array{
     *     id: int, sort: int, label: string, value: string, dictType: string, status: int, colorType: ?string,
     *     cssClass: ?string, remark: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'sort' => $this->sort,
            'label' => $this->label,
            'value' => $this->value,
            'dictType' => $this->dictType,
            'status' => $this->status,
            'colorType' => $this->colorType,
            'cssClass' => $this->cssClass,
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * DictDataSimpleRespVO。
     *
     * @return array{dictType: string, value: string, label: string, colorType: ?string, cssClass: ?string}
     */
    public function toSimpleRespVO(): array
    {
        return [
            'dictType' => $this->dictType,
            'value' => $this->value,
            'label' => $this->label,
            'colorType' => $this->colorType,
            'cssClass' => $this->cssClass,
        ];
    }
}
