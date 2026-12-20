<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class DataSourceConfigSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'url' => 'string',
        'username' => 'string',
        'password' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $url,
        public string $username,
        public string $password,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notNull('数据源名称不能为空')],
            'url' => [Validation::notNull('数据源连接不能为空')],
            'username' => [Validation::notNull('用户名不能为空')],
            'password' => [Validation::notNull('密码不能为空')],
        ]);

        return new self($data['id'], (string) $data['name'], (string) $data['url'], (string) $data['username'], (string) $data['password']);
    }
}
