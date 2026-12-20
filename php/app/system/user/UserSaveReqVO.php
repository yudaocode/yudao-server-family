<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\binding\LongList;
use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java UserSaveReqVO（创建、修改共用；username、nickname、remark、deptId、postIds、email、mobile、sex、avatar 带
 * @DiffLogField）。postIds 为 null 表示没传或显式 null；含 null 成员时记在 LongList 里，由 Service 按「岗位不存在」处理。
 */
final readonly class UserSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'username' => 'string',
        'nickname' => 'string',
        'remark' => 'string',
        'deptId' => 'long',
        'postIds' => 'longs',
        'email' => 'string',
        'mobile' => 'string',
        'sex' => 'int',
        'avatar' => 'string',
        'password' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public ?string $username,
        public ?string $nickname,
        public ?string $remark,
        public ?int $deptId,
        public ?LongList $postIds,
        public ?string $email,
        public ?string $mobile,
        public ?int $sex,
        public ?string $avatar,
        public ?string $password,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'username' => [
                Validation::notBlank('用户账号不能为空'),
                Validation::pattern('/^[a-zA-Z0-9]{4,30}\z/', '用户账号由 数字、字母 组成'),
                Validation::length(4, 30, '用户账号长度为 4-30 个字符'),
            ],
            'nickname' => [Validation::length(0, 30, '用户昵称长度不能超过30个字符')],
            'email' => [
                Validation::email('邮箱格式不正确'),
                Validation::length(0, 50, '邮箱长度不能超过 50 个字符'),
            ],
            'mobile' => [Validation::mobile('手机号格式不正确')],
            'password' => [Validation::length(4, 16, '密码长度为 4-16 位')],
            // isPasswordValid：修改时不需要密码，创建时密码不能为 null 或空串（ObjectUtil.isAllNotEmpty）
            'passwordValid' => [
                Validation::assertTrue(
                    static fn(array $d): bool => $d['id'] !== null || ($d['password'] !== null && $d['password'] !== ''),
                    '密码不能为空',
                ),
            ],
        ]);

        return new self(
            $data['id'],
            $data['username'],
            $data['nickname'],
            $data['remark'],
            $data['deptId'],
            $data['postIds'],
            $data['email'],
            $data['mobile'],
            $data['sex'],
            $data['avatar'],
            $data['password'],
        );
    }

    /**
     * 非 null 的岗位编号（Java HashSet 去重后的集合，不含 null 成员）。
     *
     * @return list<int>
     */
    public function postIdValues(): array
    {
        return $this->postIds === null ? [] : $this->postIds->values;
    }
}
