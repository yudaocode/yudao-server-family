<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

/**
 * Java TenantSaveReqVO（创建、修改共用；username、password 只在创建时用）。
 */
final readonly class TenantSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'contactName' => 'string',
        'contactMobile' => 'string',
        'status' => 'int',
        'websites' => 'strings',
        'packageId' => 'long',
        'expireTime' => 'datetime',
        'accountCount' => 'int',
        'username' => 'string',
        'password' => 'string',
    ];

    /**
     * @param list<string|null>|null $websites null 成员保留（写库时成为文本 `null`，查重时跳过）
     */
    public function __construct(
        public ?int $id,
        public string $name,
        public string $contactName,
        public ?string $contactMobile,
        public int $status,
        public ?array $websites,
        public int $packageId,
        public \DateTimeImmutable $expireTime,
        public int $accountCount,
        public ?string $username,
        public ?string $password,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notNull('租户名不能为空')],
            'contactName' => [Validation::notNull('联系人不能为空')],
            'status' => [Validation::notNull('租户状态')],
            'packageId' => [Validation::notNull('租户套餐编号不能为空')],
            'expireTime' => [Validation::notNull('过期时间不能为空')],
            'accountCount' => [Validation::notNull('账号数量不能为空')],
            'username' => [
                Validation::pattern('/^[a-zA-Z0-9]{4,30}\z/', '用户账号由 数字、字母 组成'),
                Validation::length(4, 30, '用户账号长度为 4-30 个字符'),
            ],
            'password' => [Validation::length(4, 16, '密码长度为 4-16 位')],
            // isUsernameValid：修改时不需要；创建时账号、密码都不能为 null 或空串（ObjectUtil.isAllNotEmpty）
            'usernameValid' => [
                Validation::assertTrue(
                    static fn(array $d): bool => $d['id'] !== null
                        || (($d['username'] ?? '') !== '' && ($d['password'] ?? '') !== ''),
                    '用户账号、密码不能为空',
                ),
            ],
        ]);
        $expireTime = $data['expireTime'];
        if (!$expireTime instanceof \DateTimeImmutable) {
            throw new \LogicException('expireTime 已校验非空');
        }

        return new self(
            $data['id'],
            (string) $data['name'],
            (string) $data['contactName'],
            $data['contactMobile'],
            (int) $data['status'],
            $data['websites'],
            (int) $data['packageId'],
            $expireTime,
            (int) $data['accountCount'],
            $data['username'],
            $data['password'],
        );
    }
}
