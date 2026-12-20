<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class FileCreateReqVO
{
    private const array TYPES = [
        'configId' => 'long',
        'path' => 'string',
        'name' => 'string',
        'url' => 'string',
        'type' => 'string',
        'size' => 'long',
    ];

    public function __construct(
        public int $configId,
        public string $path,
        public string $name,
        public string $url,
        public ?string $type,
        public ?int $size,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'configId' => [Validation::notNull('文件配置编号不能为空')],
            'path' => [Validation::notNull('文件路径不能为空')],
            'name' => [Validation::notNull('原文件名不能为空')],
            'url' => [Validation::notNull('文件 URL不能为空')],
        ]);

        return new self(
            (int) $data['configId'],
            (string) $data['path'],
            (string) $data['name'],
            (string) $data['url'],
            $data['type'],
            $data['size'],
        );
    }
}
