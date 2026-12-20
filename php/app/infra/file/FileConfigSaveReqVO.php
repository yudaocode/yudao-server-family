<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class FileConfigSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'storage' => 'int',
        'config' => 'map',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public int $storage,
        public \stdClass $config,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notNull('配置名不能为空')],
            'storage' => [Validation::notNull('存储器不能为空')],
            'config' => [Validation::notNull('存储配置不能为空')],
        ]);
        $config = $data['config'];
        assert($config instanceof \stdClass);

        return new self($data['id'], (string) $data['name'], (int) $data['storage'], $config, $data['remark']);
    }
}
