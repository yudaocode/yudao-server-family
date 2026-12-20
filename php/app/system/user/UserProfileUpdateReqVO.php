<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java UserProfileUpdateReqVO。
 */
final readonly class UserProfileUpdateReqVO
{
    private const array TYPES = [
        'nickname' => 'string',
        'email' => 'string',
        'mobile' => 'string',
        'sex' => 'int',
        'avatar' => 'string',
    ];

    public function __construct(
        public ?string $nickname,
        public ?string $email,
        public ?string $mobile,
        public ?int $sex,
        public ?string $avatar,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'nickname' => [Validation::length(0, 30, '用户昵称长度不能超过 30 个字符')],
            'email' => [
                Validation::email('邮箱格式不正确'),
                Validation::length(0, 50, '邮箱长度不能超过 50 个字符'),
            ],
            'mobile' => [Validation::length(11, 11, '手机号长度必须 11 位')],
            'avatar' => [Validation::url('头像地址格式不正确')],
        ]);

        return new self($data['nickname'], $data['email'], $data['mobile'], $data['sex'], $data['avatar']);
    }
}
