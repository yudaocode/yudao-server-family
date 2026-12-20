<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * category 的 @Size 文案沿用 Java 的「参数名称不能超过 50 个字符」。
 */
final readonly class ConfigSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'category' => 'string',
        'name' => 'string',
        'key' => 'string',
        'value' => 'string',
        'visible' => 'bool',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $category,
        public string $name,
        public string $key,
        public string $value,
        public bool $visible,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'category' => [
                Validation::notEmpty('参数分组不能为空'),
                Validation::length(0, 50, '参数名称不能超过 50 个字符'),
            ],
            'name' => [
                Validation::notBlank('参数名称不能为空'),
                Validation::length(0, 100, '参数名称不能超过 100 个字符'),
            ],
            'key' => [
                Validation::notBlank('参数键名长度不能为空'),
                Validation::length(0, 100, '参数键名长度不能超过 100 个字符'),
            ],
            'value' => [
                Validation::notBlank('参数键值不能为空'),
                Validation::length(0, 500, '参数键值长度不能超过 500 个字符'),
            ],
            'visible' => [Validation::notNull('是否可见不能为空')],
        ]);

        return new self(
            $data['id'],
            (string) $data['category'],
            (string) $data['name'],
            (string) $data['key'],
            (string) $data['value'],
            (bool) $data['visible'],
            $data['remark'],
        );
    }
}
