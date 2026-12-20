<?php

declare(strict_types=1);

namespace app\system\permission\role;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java RoleSaveReqVO（创建、修改共用；name、code、sort、status、remark 带 @DiffLogField）。
 */
final readonly class RoleSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'code' => 'string',
        'sort' => 'int',
        'status' => 'int',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $code,
        public int $sort,
        public int $status,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [
                Validation::notBlank('角色名称不能为空'),
                Validation::length(0, 30, '角色名称长度不能超过 30 个字符'),
            ],
            'code' => [
                Validation::notBlank('角色标志不能为空'),
                Validation::length(0, 100, '角色标志长度不能超过 100 个字符'),
            ],
            'sort' => [Validation::notNull('显示顺序不能为空')],
            'status' => [
                Validation::notNull('状态不能为空'),
                Validation::in([0, 1], '状态必须是 [0, 1]'),
            ],
            'remark' => [Validation::length(0, 500, '备注长度不能超过 500 个字符')],
        ]);

        return new self($data['id'], (string) $data['name'], (string) $data['code'], (int) $data['sort'], (int) $data['status'], $data['remark']);
    }

    /**
     * 租户创建时内置的租户管理员角色（TenantServiceImpl#createRole）：不经过接口校验。
     */
    public static function of(string $name, string $code, int $sort, ?string $remark): self
    {
        return new self(null, $name, $code, $sort, 0, $remark);
    }
}
