<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class DeptSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'parentId' => 'long',
        'sort' => 'int',
        'leaderUserId' => 'long',
        'phone' => 'string',
        'email' => 'string',
        'status' => 'int',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public ?int $parentId,
        public int $sort,
        public ?int $leaderUserId,
        public ?string $phone,
        public ?string $email,
        public int $status,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [
                Validation::notBlank('部门名称不能为空'),
                Validation::length(0, 30, '部门名称长度不能超过 30 个字符'),
            ],
            'sort' => [Validation::notNull('显示顺序不能为空')],
            'phone' => [Validation::length(0, 11, '联系电话长度不能超过11个字符')],
            'email' => [
                Validation::email('邮箱格式不正确'),
                Validation::length(0, 50, '邮箱长度不能超过 50 个字符'),
            ],
            'status' => [
                Validation::notNull('状态不能为空'),
                Validation::in([0, 1], '修改状态必须是 [0, 1]'),
            ],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            $data['parentId'],
            (int) $data['sort'],
            $data['leaderUserId'],
            $data['phone'],
            $data['email'],
            (int) $data['status'],
        );
    }

    /**
     * DeptServiceImpl 里 parentId 为 null 时按根部门处理。
     */
    public function parentIdOrRoot(): int
    {
        return $this->parentId ?? DeptDO::PARENT_ID_ROOT;
    }
}
