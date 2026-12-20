<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java UserUpdateStatusReqVO。status 另有 @InDict(type = common_status)，由 Controller 查字典校验（Bean Validation
 * 阶段，先于权限判定）。
 */
final readonly class UserUpdateStatusReqVO
{
    private const array TYPES = ['id' => 'long', 'status' => 'int'];

    public function __construct(
        public int $id,
        public int $status,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'id' => [Validation::notNull('角色编号不能为空')],
            'status' => [
                Validation::notNull('状态不能为空'),
                Validation::in([0, 1], '修改状态必须是 [0, 1]'),
            ],
        ]);

        return new self((int) $data['id'], (int) $data['status']);
    }
}
