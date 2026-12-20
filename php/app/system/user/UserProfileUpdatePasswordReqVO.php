<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java UserProfileUpdatePasswordReqVO。
 */
final readonly class UserProfileUpdatePasswordReqVO
{
    private const array TYPES = ['oldPassword' => 'string', 'newPassword' => 'string'];

    public function __construct(
        public string $oldPassword,
        public string $newPassword,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'oldPassword' => [
                Validation::notEmpty('旧密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
            'newPassword' => [
                Validation::notEmpty('新密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
        ]);

        return new self((string) $data['oldPassword'], (string) $data['newPassword']);
    }
}
