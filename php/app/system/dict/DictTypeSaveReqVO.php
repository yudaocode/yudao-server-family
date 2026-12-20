<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class DictTypeSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'type' => 'string',
        'status' => 'int',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $type,
        public int $status,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [
                Validation::notBlank('字典名称不能为空'),
                Validation::length(0, 100, '字典类型名称长度不能超过100个字符'),
            ],
            'type' => [
                Validation::notNull('字典类型不能为空'),
                Validation::length(0, 100, '字典类型类型长度不能超过 100 个字符'),
            ],
            'status' => [Validation::notNull('状态不能为空')],
        ]);

        return new self($data['id'], (string) $data['name'], (string) $data['type'], (int) $data['status'], $data['remark']);
    }
}
