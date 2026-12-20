<?php

declare(strict_types=1);

namespace app\system\post;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class PostSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'code' => 'string',
        'sort' => 'int',
        'status' => 'int',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $code,
        public int $sort,
        public ?int $status,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [
                Validation::notBlank('岗位名称不能为空'),
                Validation::length(0, 50, '岗位名称长度不能超过 50 个字符'),
            ],
            'code' => [
                Validation::notBlank('岗位编码不能为空'),
                Validation::length(0, 64, '岗位编码长度不能超过64个字符'),
            ],
            'sort' => [Validation::notNull('显示顺序不能为空')],
            'status' => [Validation::in([0, 1], '必须在指定范围 [0, 1]')],
        ]);

        return new self($data['id'], (string) $data['name'], (string) $data['code'], (int) $data['sort'], $data['status'], $data['remark']);
    }
}
