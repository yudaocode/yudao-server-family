<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class AuthRegisterReqVO
{
    private const array TYPES = [
        'captchaVerification' => 'string',
        'username' => 'string',
        'nickname' => 'string',
        'password' => 'string',
    ];

    public function __construct(
        public ?string $captchaVerification,
        public string $username,
        public string $nickname,
        public string $password,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'username' => [
                Validation::notBlank('用户账号不能为空'),
                Validation::length(4, 30, '用户账号长度为 4-30 个字符'),
                Validation::pattern('/^[a-zA-Z0-9]{4,30}\z/', '用户账号由 数字、字母 组成'),
            ],
            'nickname' => [
                Validation::notBlank('用户昵称不能为空'),
                Validation::length(0, 30, '用户昵称长度不能超过 30 个字符'),
            ],
            'password' => [
                Validation::notEmpty('密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
        ]);

        return new self($data['captchaVerification'], (string) $data['username'], (string) $data['nickname'], (string) $data['password']);
    }
}
