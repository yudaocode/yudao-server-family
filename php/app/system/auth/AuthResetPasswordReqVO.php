<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class AuthResetPasswordReqVO
{
    private const array TYPES = [
        'password' => 'string',
        'mobile' => 'string',
        'code' => 'string',
    ];

    public function __construct(
        public string $password,
        public string $mobile,
        public string $code,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'password' => [
                Validation::notEmpty('密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
            'mobile' => [
                Validation::notEmpty('手机号不能为空'),
                Validation::mobile('手机号格式不正确'),
            ],
            'code' => [
                Validation::notEmpty('手机手机短信验证码不能为空'),
            ],
        ]);

        return new self((string) $data['password'], (string) $data['mobile'], (string) $data['code']);
    }
}
