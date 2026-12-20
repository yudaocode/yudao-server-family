<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class AuthSmsLoginReqVO
{
    private const array TYPES = [
        'mobile' => 'string',
        'code' => 'string',
    ];

    public function __construct(
        public string $mobile,
        public string $code,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'mobile' => [
                Validation::notEmpty('手机号不能为空'),
                Validation::mobile('手机号格式不正确'),
            ],
            'code' => [
                Validation::notEmpty('验证码不能为空'),
            ],
        ]);

        return new self((string) $data['mobile'], (string) $data['code']);
    }
}
