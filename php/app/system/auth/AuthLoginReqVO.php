<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
use app\system\enums\SocialType;
use app\system\social\SocialUserBindReqVO;

final readonly class AuthLoginReqVO
{
    private const array TYPES = [
        'captchaVerification' => 'string',
        'username' => 'string',
        'password' => 'string',
        'socialType' => 'int',
        'socialCode' => 'string',
        'socialState' => 'string',
    ];

    public function __construct(
        public ?string $captchaVerification,
        public string $username,
        public string $password,
        public ?int $socialType,
        public ?string $socialCode,
        public ?string $socialState,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'username' => [
                Validation::notEmpty('登录账号不能为空'),
                Validation::length(4, 30, '账号长度为 4-30 位'),
                Validation::pattern('/^[a-zA-Z0-9]{4,30}\z/', '账号格式为数字以及字母'),
            ],
            'password' => [
                Validation::notEmpty('密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
            'socialType' => [
                Validation::in(SocialType::ARRAYS, '必须在指定范围 [' . implode(', ', SocialType::ARRAYS) . ']'),
            ],
            'socialCodeValid' => [
                Validation::assertTrue(
                    static fn(array $d): bool => $d['socialType'] === null || ($d['socialCode'] ?? '') !== '',
                    '授权码不能为空',
                ),
            ],
            'socialStateValid' => [
                Validation::assertTrue(
                    static fn(array $d): bool => $d['socialType'] === null || ($d['socialState'] ?? '') !== '',
                    '授权 state 不能为空',
                ),
            ],
            // 授权码与 state 限 256 个字符（Java 不限制，同 Go）
            'socialCodeLength' => [
                Validation::assertTrue(static fn(array $d): bool => SocialUserBindReqVO::withinMaxChars($d['socialCode']), SocialUserBindReqVO::AUTH_CODE_TOO_LONG),
            ],
            'socialStateLength' => [
                Validation::assertTrue(static fn(array $d): bool => SocialUserBindReqVO::withinMaxChars($d['socialState']), SocialUserBindReqVO::AUTH_STATE_TOO_LONG),
            ],
        ]);

        return new self(
            $data['captchaVerification'],
            (string) $data['username'],
            (string) $data['password'],
            $data['socialType'],
            $data['socialCode'],
            $data['socialState'],
        );
    }
}
