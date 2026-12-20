<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class DictDataSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'sort' => 'int',
        'label' => 'string',
        'value' => 'string',
        'dictType' => 'string',
        'status' => 'int',
        'colorType' => 'string',
        'cssClass' => 'string',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public int $sort,
        public string $label,
        public string $value,
        public string $dictType,
        public int $status,
        public ?string $colorType,
        public ?string $cssClass,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'sort' => [Validation::notNull('显示顺序不能为空')],
            'label' => [
                Validation::notBlank('字典标签不能为空'),
                Validation::length(0, 100, '字典标签长度不能超过100个字符'),
            ],
            'value' => [
                Validation::notBlank('字典键值不能为空'),
                Validation::length(0, 100, '字典键值长度不能超过100个字符'),
            ],
            'dictType' => [
                Validation::notBlank('字典类型不能为空'),
                Validation::length(0, 100, '字典类型长度不能超过100个字符'),
            ],
            'status' => [
                Validation::notNull('状态不能为空'),
                Validation::in([0, 1], '修改状态必须是 [0, 1]'),
            ],
        ]);

        return new self(
            $data['id'],
            (int) $data['sort'],
            (string) $data['label'],
            (string) $data['value'],
            (string) $data['dictType'],
            (int) $data['status'],
            $data['colorType'],
            $data['cssClass'],
            $data['remark'],
        );
    }
}
