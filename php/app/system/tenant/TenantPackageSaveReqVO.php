<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\web\binding\LongList;
use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java TenantPackageSaveReqVO。menuIds 含 null 成员时 Java 把 null 存进 JSON 列，PHP 不保存 null 成员，由 Service 按
 * 系统异常拒绝（同 Go）。
 */
final readonly class TenantPackageSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'status' => 'int',
        'remark' => 'string',
        'menuIds' => 'longs',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public int $status,
        public ?string $remark,
        public LongList $menuIds,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notEmpty('套餐名不能为空')],
            'status' => [
                Validation::notNull('状态不能为空'),
                Validation::in([0, 1], '状态必须是 [0, 1]'),
            ],
            'menuIds' => [Validation::notNull('关联的菜单编号不能为空')],
        ]);
        $menuIds = $data['menuIds'];
        if (!$menuIds instanceof LongList) {
            throw new \LogicException('menuIds 已校验非空');
        }

        return new self($data['id'], (string) $data['name'], (int) $data['status'], $data['remark'], $menuIds);
    }
}
