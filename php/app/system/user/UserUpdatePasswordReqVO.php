<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java UserUpdatePasswordReqVO。
 */
final readonly class UserUpdatePasswordReqVO
{
    private const array TYPES = ['id' => 'long', 'password' => 'string'];

    public function __construct(
        public int $id,
        public string $password,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'id' => [Validation::notNull('用户编号不能为空')],
            'password' => [
                Validation::notEmpty('密码不能为空'),
                Validation::length(4, 16, '密码长度为 4-16 位'),
            ],
        ]);

        return new self((int) $data['id'], (string) $data['password']);
    }
}
